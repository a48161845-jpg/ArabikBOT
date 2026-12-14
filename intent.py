"""Классификатор ответов на русском.

Порт логики из ArabikBOT, упрощённый: одна метка на сообщение.
Метки: stop, refusal, source, agree, question, later, greeting, unclear.
"""

import re

STOP_PHRASES = (
    "не пиши", "не пишите", "не надо писать", "не беспокой", "не беспокойте",
    "отпиши", "отпишитесь", "прекрати писать", "хватит писать", "удали мой",
    "удалите мой", "пожалуюсь", "заблокирую", "буду жаловаться", "это спам",
)
STOP_WORDS = {
    "стоп", "хватит", "отстань", "отстаньте", "отвали", "отвалите",
    "прекрати", "прекратите", "замолчи", "замолчите", "спам", "бан",
}

REFUSAL_PHRASES = (
    "не интересно", "неинтересно", "не нужно", "не надо", "не хочу",
    "не актуально", "неактуально", "не буду", "не мое", "не моё",
    "спасибо не надо", "спс не надо", "нет спасибо", "нет, спасибо",
    "не для меня", "мне не подходит", "не подходит",
)
REFUSAL_WORDS = {
    "нет", "пас", "отказ", "отказываюсь", "не", "неа", "не-а",
}

AGREE_PHRASES = (
    "давай ссылку", "давай сюда", "скинь ссылку", "кинь ссылку",
    "пришли ссылку", "дай ссылку", "расскажи подробнее", "а можно",
    "можно ссылку", "да, давай", "давай", "конечно", "согласен", "согласна",
)
AGREE_WORDS = {
    "да", "ага", "угу", "ок", "окей", "хорошо", "го", "плюс", "+",
    "интересно", "скинь", "скиньте", "кидай", "кинь", "киньте", "пришли",
    "пришлите", "можно", "хочу", "подходит", "актуально", "расскажи",
    "расскажите", "подробнее", "дай", "дайте", "беру", "сойдет", "сойдёт",
    "валяй", "погнали",
}

QUESTION_PHRASES = (
    "сколько платят", "сколько стоит", "что делать", "как это работает",
    "как работает", "что нужно", "какие условия", "есть ли", "можно ли",
    "а что", "а как", "а сколько", "а зачем", "а где", "а кто",
)
QUESTION_WORDS = {
    "что", "как", "сколько", "зачем", "где", "кто", "почему", "куда",
    "когда", "какие", "какой", "какая", "какое", "чем", "платят", "платите",
    "оплата", "оплачивается", "условия", "правила", "легально", "безопасно",
    "развод", "кидалово", "бесплатно", "вложения", "вложение", "обман",
}

SOURCE_PHRASES = (
    "откуда у тебя", "откуда у вас", "откуда мой", "откуда мой номер",
    "откуда контакт", "откуда номер", "где взял", "где взяли", "где нашел",
    "где нашли", "как нашел", "как нашли", "кто дал", "откуда вы",
)
SOURCE_WORDS = {"откуда"}

LATER_PHRASES = (
    "не сейчас", "сейчас некогда", "давай позже", "напиши позже",
    "напишите позже", "позже напишу", "потом напишу", "завтра напишу",
    "вечером напишу",
)
LATER_WORDS = {"позже", "потом", "завтра", "вечером", "позднее"}

GREETING_PHRASES = (
    "добрый день", "добрый вечер", "доброе утро", "доброго дня",
)
GREETING_WORDS = {
    "привет", "приветствую", "здравствуйте", "здравствуй", "хай", "ку",
    "салют", "хелло", "hello", "hi", "hey",
}

LABELS = {
    "stop": "стоп-слово",
    "refusal": "отказ",
    "source": "откуда контакт",
    "agree": "согласие",
    "question": "вопрос",
    "later": "позже",
    "greeting": "приветствие",
    "unclear": "непонятно",
}

_TOKEN_RE = re.compile(r"[a-zа-я0-9+]+")


def normalize(text: str) -> str:
    low = str(text or "").lower().replace("ё", "е")
    low = low.replace("—", " ").replace("–", " ")
    low = re.sub(r"[^a-zа-я0-9+\s?]", " ", low)
    return re.sub(r"\s+", " ", low).strip()


def tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(normalize(text))


def _has_phrase(low: str, phrases: tuple[str, ...]) -> bool:
    padded = f" {low} "
    return any(f" {p} " in padded for p in phrases)


def classify(text: str) -> str:
    low = normalize(text)
    if not low:
        return "unclear"

    toks = tokens(low)

    if _has_phrase(low, STOP_PHRASES) or any(t in STOP_WORDS for t in toks):
        return "stop"

    if _has_phrase(low, REFUSAL_PHRASES):
        return "refusal"
    if any(t in REFUSAL_WORDS for t in toks):
        return "refusal"

    if _has_phrase(low, SOURCE_PHRASES) or any(t in SOURCE_WORDS for t in toks):
        return "source"

    if _has_phrase(low, LATER_PHRASES) or any(t in LATER_WORDS for t in toks):
        return "later"

    if _has_phrase(low, AGREE_PHRASES) or any(t in AGREE_WORDS for t in toks):
        return "agree"

    if "?" in low or _has_phrase(low, QUESTION_PHRASES) or any(
        t in QUESTION_WORDS for t in toks
    ):
        return "question"

    if _has_phrase(low, GREETING_PHRASES) or any(t in GREETING_WORDS for t in toks):
        return "greeting"

    return "unclear"


def is_question(text: str) -> bool:
    return classify(text) == "question"
