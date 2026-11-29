import json

import httpx
import pytest

from tools.deepseek_review import ENDPOINT, MODEL, assess


@pytest.mark.parametrize(("finish_reason", "slide", "expected"), [
    ("stop", 1, None),
    ("length", 1, "Incomplete"),
    ("stop", 2, "nonexistent slide"),
])
def test_review_sends_images_and_validates_response(finish_reason, slide, expected):
    def handler(request):
        assert str(request.url) == ENDPOINT
        data = json.loads(request.content)
        assert data["model"] == MODEL
        assert data["response_format"] == {"type": "json_object"}
        assert "tools" not in data
        content = data["messages"][1]["content"]
        assert "83 сеанса" in content[0]["text"]
        assert content[2]["image_url"]["url"] == "data:image/jpeg;base64,example"
        result = {
            "findings": [{
                "slide": slide, "severity": "major", "criterion": "factual_accuracy",
                "problem": "Единица измерения изменилась", "evidence": "В докладе 83 сеанса",
            }],
            "uncertain": [],
        }
        return httpx.Response(200, json={"choices": [{
            "finish_reason": finish_reason, "message": {"content": json.dumps(result)},
        }], "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                       "total_tokens": 120, "unknown": "not in the report"}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        if expected:
            with pytest.raises(ValueError, match=expected):
                assess(client, "В докладе 83 сеанса", [["83 процента"]], ["example"])
        else:
            result, usage = assess(
                client, "В докладе 83 сеанса", [["83 процента"]], ["example"]
            )
            assert usage == {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
            assert result.findings[0].slide == 1
