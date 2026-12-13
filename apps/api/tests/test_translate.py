"""中文导读
--------
无 Key 时的翻译降级：zh 与非 zh 都原样返回并标记 ``local``，绝不伪造译文。
"""

from app.services.llm import translate_text


# 保护中文直通：目标语言是 zh 时原样返回，model=local，不调外部模型。
def test_translate_to_chinese_is_passthrough() -> None:
    text, model = translate_text("锦纶 82% / 氨纶 18%", "zh")
    assert text == "锦纶 82% / 氨纶 18%"
    assert model == "local"


# 保护无 Key 时的翻译降级：非中文目标也原样返回并标记 local，不伪造翻译结果。
def test_translate_non_chinese_is_passthrough() -> None:
    text, model = translate_text("Nylon 82% / Spandex 18%", "en")
    assert text == "Nylon 82% / Spandex 18%"
    assert model == "local"
