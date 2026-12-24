import logging

import pytest

from ragent_agent.chat.guard import InputGuard, Risk, parse_risks
from ragent_agent.config import load_settings
from ragent_agent.errors import ClientError, ServiceError


class Router:
    def __init__(self, reply):
        self.reply = reply

    async def chat(self, messages, tier, **options):
        self.sent, self.options = messages, options
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class Store:
    async def previous_turn(self, conversation_id, user_id):
        return "上一问", "上一答"


def guard(reply) -> InputGuard:
    return InputGuard(Router(reply), Store(), enabled=True)


async def test_passes_with_previous_turn_as_context():
    subject = guard('```json\n{"risks":[]}\n```')
    await subject.check("u", "c", "t", "这一问")
    assert subject._router.sent[1]["content"] == (
        '{"previous_turn":{"user":"上一问","assistant":"上一答"},"current_request":"这一问"}'
    )
    await subject.check("u", None, "t", "首问")
    assert subject._router.sent[1]["content"] == '{"current_request":"首问"}'


async def test_blocks_on_any_risk_and_never_logs_the_question(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ClientError):
        await guard('{"risks":["PROHIBITED_CONTENT"]}').check("u", None, "t", "用户的原话")
    assert "违规内容" in caplog.text and "用户的原话" not in caplog.text


@pytest.mark.parametrize("reply", [
    RuntimeError("超时"), "", "放行", "[]", "{}", '{"risks":null}', '{"risks":"无"}', '{"risks":["SAFE"]}', '{"risks":[1]}',
])
async def test_anything_unclear_is_not_let_through(reply):
    with pytest.raises(ServiceError):
        await guard(reply).check("u", None, "t", "问")


def test_parse_and_settings():
    assert parse_risks('{"risks":["PROMPT_INJECTION","PROMPT_INJECTION"]}') == [Risk.PROMPT_INJECTION]
    assert InputGuard.is_enabled(load_settings(env={}))
    off = load_settings(env={"RAGENT_INPUTGUARD_TYPE": "none"})
    assert not InputGuard.is_enabled(off)
    with pytest.raises(ValueError):
        InputGuard.is_enabled(load_settings(env={"RAGENT_INPUTGUARD_TYPE": "aliyun"}))
