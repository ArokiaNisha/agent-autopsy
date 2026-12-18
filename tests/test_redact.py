import json

from autopsy.redact import redact_fields, redact_text


def red(s):
    return redact_text(s)[0]


def test_masks_sk_style_api_keys():
    out = red("key=sk-proj-AbCdEf1234567890XyZ and more")
    assert "AbCdEf1234567890" not in out and "[REDACTED_API_KEY]" in out


def test_masks_bc_live_keys():
    out = red("Authorization uses bc_live_a1b2c3d4e5f6g7h8")
    assert "a1b2c3d4" not in out and "[REDACTED_API_KEY]" in out


def test_masks_bearer_tokens_but_keeps_the_word_bearer():
    out = red("Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.def")
    assert "Bearer [REDACTED_TOKEN]" in out and "eyJhbGci" not in out


def test_masks_aws_access_key_ids_and_secret_keys():
    out = red("AKIAIOSFODNN7EXAMPLE\naws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
    assert "[REDACTED_AWS_KEY]" in out
    assert "aws_secret_access_key = [REDACTED_SECRET]" in out
    assert "wJalrXUtnFEMI" not in out


def test_masks_password_in_text_and_in_json_without_breaking_the_json():
    assert red("db password=hunter2 ok") == "db password=[REDACTED_SECRET] ok"
    out = red('{"user": "ravi", "password": "hunter2", "n": 1}')
    assert json.loads(out) == {"user": "ravi", "password": "[REDACTED_SECRET]", "n": 1}


def test_masks_email_addresses():
    assert red("Email priya@example.com and cc a.b+c@mail.co.in please") == \
        "Email [REDACTED_EMAIL] and cc [REDACTED_EMAIL] please"


def test_masks_phone_numbers():
    assert red("call +91 98765 43210 now") == "call [REDACTED_PHONE] now"
    assert red("mobile 9876543210") == "mobile [REDACTED_PHONE]"
    assert red("tel 415-555-0132") == "tel [REDACTED_PHONE]"


def test_masks_private_key_blocks():
    out = red("x\n-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----\ny")
    assert out == "x\n[REDACTED_PRIVATE_KEY]\ny"


def test_false_positives_ordinary_text_is_unchanged():
    samples = [
        "Look up the status of order ORD-10482 for a customer.",
        '{"tool": "issue_refund", "arguments": {"order_id": "ORD-5531", "amount": 1200}}',
        "Create a ticket on 2026-11-16 for SKU-88, price 54990 INR, qty 2.",
        "The password field is required but the tool does not validate it.",
        "Send the Authorization header as Bearer authentication, not Basic.",
        "max_tokens: 8000 and temperature: 0.2",
        "A task-driven sk-learn style variable name like sk-x is short.",
        "Version 1.2.3 released at 12:30, ticket #12345678",
    ]
    for s in samples:
        assert redact_text(s) == (s, {}), s


def test_false_positive_object_value_after_secret_like_key_keeps_json_valid():
    schema = '{"properties": {"password": {"type": "string"}, "api_key": ["a"]}}'
    assert redact_text(schema) == (schema, {})


def test_redact_fields_counts_and_applied_flag():
    clean, summary = redact_fields({"objective": "mail a@b.com", "tool_call": "password=x1", "notes": "clean"})
    assert summary["applied"] is True and summary["total"] == 2
    assert summary["counts"] == {"secret_value": 1, "email": 1}
    assert clean["notes"] == "clean"
    assert redact_fields({"objective": "nothing secret here"})[1] == {"applied": False, "total": 0, "counts": {}}


def test_non_string_input_is_treated_as_empty():
    assert redact_text(None) == ("", {})
