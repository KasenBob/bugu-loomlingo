"""中文导读
--------
翻译降级策略回归：
- 目标语言是中文且源文以中文为主：原样返回并标 ``local``，不调模型；
- 其他情况（包括源文不含中文、但目标为 en/id/th）：必须真调 LLM；
  无 Key/调用失败要抛 ``CopyGenerationError``（单条接口 502），
  不能再“原样返回 + 标 local”伪装成功；
- 批量接口的 model/mock 按子项真实汇总：只有真实模型成功才算非 mock。
"""

from types import SimpleNamespace

import pytest

from app.routes import translate_batch
from app.schemas import TranslateBatchRequest
from app.services import llm
from app.services.llm import CopyGenerationError, translate_text


# 保护中文直通：目标语言是 zh 且源文是中文时原样返回，model=local，不调外部模型。
def test_translate_to_chinese_is_passthrough() -> None:
    text, model = translate_text("锦纶 82% / 氨纶 18%", "zh")
    assert text == "锦纶 82% / 氨纶 18%"
    assert model == "local"


# 保护“非中文源文也要真翻译”：英→印尼不能原样返回并标 local。
def test_translate_non_chinese_source_calls_llm(monkeypatch) -> None:
    calls: list[dict] = []

    def fake_post(body, settings):
        calls.append(body)
        return {"choices": [{"message": {"content": "Nilon 82% / Spandex 18%"}}]}

    monkeypatch.setattr(llm, "_post", fake_post)
    monkeypatch.setattr(
        llm,
        "get_settings",
        lambda: SimpleNamespace(deepseek_model="fake-model", deepseek_api_key="k"),
    )
    text, model = translate_text("Nylon 82% / Spandex 18%", "id")
    assert text == "Nilon 82% / Spandex 18%"
    assert model == "fake-model"
    assert len(calls) == 1


# 保护显式失败：没有 Key/模型不可用时抛错，调用方返回 502/记 failed，不伪造译文。
def test_translate_without_key_fails_explicitly(monkeypatch) -> None:
    monkeypatch.setattr(llm.time, "sleep", lambda _seconds: None)
    with pytest.raises(CopyGenerationError, match="翻译失败"):
        translate_text("Nylon 82% / Spandex 18%", "en")


# 保护外语结果校验：目标为 th 时输出里夹中文也要报错，不能默默当成功。
def test_translate_rejects_chinese_in_non_chinese_target(monkeypatch) -> None:
    monkeypatch.setattr(
        llm,
        "_post",
        lambda body, settings: {
            "choices": [{"message": {"content": "ไนลอน 82% 中文"}}]
        },
    )
    with pytest.raises(CopyGenerationError, match="仍含中文"):
        translate_text("Nylon 82%", "th")


# 保护批量汇总字段：有真实模型时 model=模型名/mock=False；全本地或全失败时
# model=local/mock=True，failed 准确反映失败条数（不能让前端误以为都翻好了）。
def test_batch_reports_real_model_and_mock(monkeypatch) -> None:
    def fake_translate(text: str, target_language: str) -> tuple[str, str]:
        if text == "bad":
            raise CopyGenerationError("boom")
        if text == "local":
            return "本地", "local"
        return f"ok-{text}", "fake-model"

    monkeypatch.setattr("app.routes.translate_text", fake_translate)

    mixed = translate_batch(
        TranslateBatchRequest(texts=["a", "bad", "local"], target_language="en")
    )
    assert mixed.translations == ["ok-a", "", "本地"]
    assert mixed.failed == 1
    assert mixed.model == "fake-model"
    assert mixed.mock is False

    local_only = translate_batch(
        TranslateBatchRequest(texts=["local", "bad"], target_language="en")
    )
    assert local_only.model == "local"
    assert local_only.mock is True
    assert local_only.failed == 1
