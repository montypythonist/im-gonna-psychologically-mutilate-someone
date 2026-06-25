import discord
from discord.ext import tasks, commands
from discord import app_commands
import aiosqlite
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TOKEN = "MTUxOTY0MDI0NTc0OTAyNjgzNw.Gi5fa9.EBzl_AcWgF7XuIpmBTqjduigHHslTtyXW1NEOc"

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)

DB_NAME = "schedules.db"

OREGON_TIMEZONE = "America/Los_Angeles"  # Oregon
TEXAS_TIMEZONE = "America/Chicago"  # Texas

TIMEZONE_CHOICES = [
    app_commands.Choice(
        name="Oregon (Pacific Time)",
        value="America/Los_Angeles"
    ),
    app_commands.Choice(
        name="Texas (Central Time)",
        value="America/Chicago"
    )
]


# database setup
async def setup_database():
    async with aiosqlite.connect(DB_NAME) as db:

        await db.execute("""
        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER NOT NULL,
            send_time TEXT NOT NULL,
            timezone TEXT NOT NULL,
            message TEXT NOT NULL
        )
        """)

        await db.commit()


# when the bot is ready, sync commands and start the scheduler
@bot.event
async def on_ready():

    await setup_database() 

    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} commands")
    except Exception as e:
        print(e)

    if not check_schedules.is_running():
        check_schedules.start()

    print(f"Logged in as {bot.user}")


# schedule command 
@bot.tree.command(
    name="schedule",
    description="Schedule a message"
)
# this is where you describe the parameters for the command
@app_commands.describe(
    date_time="YYYY-MM-DD HH:MM",
    timezone_choice="Timezone (defaults to Oregon)",
    message="Message to send"
)
# this is where you define the choices for the timezone parameter
@app_commands.choices(
    timezone_choice=TIMEZONE_CHOICES
)
# this is the function that will be called when the command is used
async def schedule(
    interaction: discord.Interaction,
    date_time: str,
    message: str,
    timezone_choice: app_commands.Choice[str] = None
):
    # parse the date_time and timezone, convert to UTC, and store in the database
    try:
        # determine the timezone to use, defaulting to Oregon if none is provided
        tz_name = (
            timezone_choice.value
            if timezone_choice
            else OREGON_TIMEZONE
        )
        # parse the date_time string into a datetime object with the specified timezone
        local_time = datetime.strptime(
            date_time,
            "%Y-%m-%d %H:%M"
        ).replace(
            tzinfo=ZoneInfo(tz_name)
        )
        # convert the local time to UTC for storage in the database
        send_time_utc = local_time.astimezone(
            timezone.utc
        )
        # store the schedule in the database
        async with aiosqlite.connect(DB_NAME) as db:
            # insert the schedule into the database
            await db.execute(
                """
                INSERT INTO schedules
                (
                    channel_id,
                    send_time,
                    timezone,
                    message
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    interaction.channel.id,
                    send_time_utc.isoformat(),
                    tz_name,
                    message
                )
            )

            await db.commit()
        # send a confirmation message to the user
        await interaction.response.send_message(
            f"Scheduled for {local_time.strftime('%Y-%m-%d %H:%M')} "
            f"({tz_name})"
        )

    except ValueError:
        # if the date_time string is not in the correct format, send an error message
        await interaction.response.send_message(
            "Format must be: YYYY-MM-DD HH:MM",
            ephemeral=True
        )


# list command 
# to list all scheduled messages, query the database and format the results for display
@bot.tree.command(
    name="listschedules",
    description="Show scheduled messages"
)
async def list_schedules(
    interaction: discord.Interaction
):
    # query the database for all scheduled messages, ordered by send_time
    async with aiosqlite.connect(DB_NAME) as db:
        # execute the query to select all schedules
        cursor = await db.execute("""
        SELECT
            id,
            send_time,
            timezone,
            message
        FROM schedules
        ORDER BY send_time
        """)
        # fetch all the results from the query
        rows = await cursor.fetchall()

    if not rows:
        # if there are no scheduled messages, send a message indicating that
        await interaction.response.send_message(
            "No scheduled messages."
        )

        return

    text = ""

    for row in rows:
        # extract the schedule details from the row
        schedule_id = row[0]
        utc_time = datetime.fromisoformat(row[1])
        timezone_name = row[2]
        message = row[3]
        # convert the UTC time to the local time in the specified timezone
        local_time = utc_time.astimezone(
            ZoneInfo(timezone_name)
        )
        # determine the timezone label for display purposes
        timezone_label = (
            "Oregon"
            if timezone_name == "America/Los_Angeles"
            else "Texas"
        )
        # format the schedule details into a string for display
        text += (
            f"ID: {schedule_id}\n"
            f"Time: {local_time.strftime('%Y-%m-%d %H:%M')}\n"
            f"Timezone: {timezone_label}\n"
            f"Message: {message}\n\n"
        )
    # send the formatted schedule details to the user, limiting the message to 2000 characters
    await interaction.response.send_message(
        text[:2000]
    )


# delete command
# to delete a scheduled message, query the database to remove the entry with the specified ID
@bot.tree.command(
    name="deleteschedule",
    description="Delete a schedule"
)
@app_commands.describe(
    id="Schedule ID"
)
async def delete_schedule(
    interaction: discord.Interaction,
    id: int
):

    async with aiosqlite.connect(DB_NAME) as db:
        # execute the query to delete the schedule with the specified ID
        cursor = await db.execute(
            """
            DELETE FROM schedules
            WHERE id = ?
            """,
            (id,)
        )
        # commit the changes to the database
        await db.commit()

    if cursor.rowcount:
        # if a row was deleted, send a confirmation message to the user
        await interaction.response.send_message(
            f"Deleted schedule #{id}"
        )

    else:
        # if no row was deleted, send a message indicating that the schedule was not found
        await interaction.response.send_message(
            "Schedule not found."
        )


# background task to check for schedules to send
@tasks.loop(seconds=30)
async def check_schedules():

    now = datetime.now(timezone.utc)

    async with aiosqlite.connect(DB_NAME) as db:

        cursor = await db.execute("""
        SELECT
            id,
            channel_id,
            send_time,
            timezone,
            message
        FROM schedules
        """)
        # fetch all the scheduled messages from the database
        rows = await cursor.fetchall()

        for row in rows:

            schedule_id = row[0]
            channel_id = row[1]
            send_time = datetime.fromisoformat(row[2])
            message = row[4]

            if now >= send_time:

                channel = bot.get_channel(
                    channel_id
                )

                if channel:

                    try:
                        await channel.send(
                            message
                        )

                    except Exception as e:
                        print(
                            f"Failed to send "
                            f"schedule {schedule_id}: {e}"
                        )

                await db.execute(
                    """
                    DELETE FROM schedules
                    WHERE id = ?
                    """,
                    (schedule_id,)
                )

        await db.commit()


# yay
bot.run(TOKEN)