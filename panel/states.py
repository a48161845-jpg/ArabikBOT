"""FSM-состояния панели."""

from aiogram.fsm.state import State, StatesGroup


class Flow(StatesGroup):
    value = State()
    acc_phone = State()
    acc_code = State()
    acc_password = State()
