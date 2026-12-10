from app.services.llm import translate_text


def test_translate_to_chinese_is_passthrough() -> None:
    text, model = translate_text("锦纶 82% / 氨纶 18%", "zh")
    assert text == "锦纶 82% / 氨纶 18%"
    assert model == "local"


def test_translate_non_chinese_is_passthrough() -> None:
    text, model = translate_text("Nylon 82% / Spandex 18%", "en")
    assert text == "Nylon 82% / Spandex 18%"
    assert model == "local"
