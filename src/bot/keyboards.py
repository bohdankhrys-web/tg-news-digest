from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

DIGEST_BUTTON_TEXT = "Отримати дайджест"


def main_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=DIGEST_BUTTON_TEXT)]],
        resize_keyboard=True,
        input_field_placeholder="Оберіть дію",
    )
