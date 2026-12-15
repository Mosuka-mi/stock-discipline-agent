from services.tool_fingerprint import tool_fingerprint


def test_fingerprint_ignores_key_order_and_whitespace():
    a = tool_fingerprint("get_quote", '{"code":"600519","date":"2026-12-01"}')
    b = tool_fingerprint("get_quote", '{ "date": "2026-12-01", "code": "600519" }')
    assert a == b


def test_fingerprint_differs_by_tool_and_args():
    a = tool_fingerprint("get_quote", '{"code":"600519"}')
    assert a != tool_fingerprint("get_quote", '{"code":"000001"}')
    assert a != tool_fingerprint("search_docs", '{"code":"600519"}')


def test_invalid_json_still_fingerprints():
    assert tool_fingerprint("x", "not-json") == tool_fingerprint("x", "not-json")
