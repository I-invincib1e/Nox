"""Owner-only, explicitly fictional terminal visual effects."""

from telebot.utils.animation import demo_frames
from telebot.utils.telegram import edit_or_reply
from telebot.utils.telegram_animation import play_terminal


def setup(ctx):
    def register(name):
        @ctx.command(
            name,
            category="NØX",
            owner_only=True,
            description="Play a finite fictional terminal animation.",
            usage=f"{ctx.settings.command_prefix}{name}",
        )
        async def demo(ctx, event, args):
            if not ctx.is_control_chat(event):
                await edit_or_reply(event, "NØX // Visual demos are restricted to control chats.")
                return
            await play_terminal(ctx, event, demo_frames(name))

    for name in ("matrix", "glitch", "decrypt"):
        register(name)
