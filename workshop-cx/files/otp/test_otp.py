"""Tests the Lambda code inside otp-backend.yaml. Needs DynamoDB Local on localhost:8000.

Run: python -m pytest files/otp
"""
import os
import re
import types
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
import pytest
import yaml

os.environ.update(AWS_ENDPOINT_URL_DYNAMODB="http://localhost:8000", AWS_DEFAULT_REGION="us-west-2",
                  AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                  TABLE_NAME="otp-test-" + uuid.uuid4().hex[:8], SENDER_EMAIL="sender@example.com")


class Cfn(yaml.SafeLoader):
    """Reads CloudFormation tags such as !Ref as None."""


Cfn.add_multi_constructor("!", lambda loader, suffix, node: None)
TEMPLATE = yaml.load((Path(__file__).parent / "otp-backend.yaml").read_text(encoding="utf-8"), Cfn)
SOURCE = TEMPLATE["Resources"]["OtpFn"]["Properties"]["Code"]["ZipFile"]


class Mail:
    def __init__(self):
        self.sent, self.broken = [], False

    def send_email(self, **kw):
        if self.broken:
            raise RuntimeError("rejected john@example.com")
        self.sent.append(kw)

    @property
    def code(self):
        return re.search(r"\d{6}", self.sent[-1]["Message"]["Body"]["Text"]["Data"])[0]


@pytest.fixture(scope="module", autouse=True)
def table():
    db = boto3.client("dynamodb")
    name = os.environ["TABLE_NAME"]
    db.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                    AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
                    KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}])
    yield
    db.delete_table(TableName=name)


@pytest.fixture
def otp():
    m = types.ModuleType("otp")
    exec(SOURCE, m.__dict__)
    m.ses = Mail()
    m.clock = 1_800_000_000
    m.time = types.SimpleNamespace(time=lambda: m.clock)
    m.customer = "CUST-" + uuid.uuid4().hex[:6].upper()
    return m


def call(m, chat, **params):
    return m.handler({"Details": {"ContactData": {"ContactId": chat}, "Parameters": params}}, None)


def send(m, chat, email="john@example.com"):
    return call(m, chat, action="send", customerId=m.customer, email=email)


def check(m, chat, code):
    return call(m, chat, action="check", code=code)


def wrong(m):
    return "999999" if m.ses.code != "999999" else "999998"


@pytest.fixture
def chat():
    return uuid.uuid4().hex


def test_correct_code_returns_the_customer_it_was_sent_for(otp, chat):
    assert send(otp, chat) == {"status": "SENT", "maskedEmail": "j***@example.com"}
    assert check(otp, chat, f"it's {otp.ses.code}") == {"status": "VERIFIED", "customerId": otp.customer}


def test_third_wrong_code_kills_it(otp, chat):
    send(otp, chat)
    assert [check(otp, chat, wrong(otp))["status"] for _ in range(3)] == ["WRONG", "WRONG", "FAILED"]
    assert check(otp, chat, otp.ses.code) == {"status": "FAILED"}


def test_expired_code(otp, chat):
    send(otp, chat)
    otp.clock += 300
    assert check(otp, chat, otp.ses.code) == {"status": "FAILED"}


def test_code_only_works_in_its_own_chat(otp, chat):
    send(otp, chat)
    assert check(otp, "another-chat", otp.ses.code) == {"status": "FAILED"}


def test_a_new_code_replaces_the_old_one(otp, chat):
    send(otp, chat)
    old = otp.ses.code
    otp.clock += 60
    send(otp, chat)
    if old != otp.ses.code:
        assert check(otp, chat, old)["status"] == "WRONG"
    assert check(otp, chat, otp.ses.code)["status"] == "VERIFIED"


def test_repeated_calls_are_safe(otp, chat):
    assert send(otp, chat) == send(otp, chat)
    assert len(otp.ses.sent) == 1
    check(otp, chat, wrong(otp))
    check(otp, chat, wrong(otp))
    assert [check(otp, chat, otp.ses.code)["status"] for _ in range(2)] == ["VERIFIED"] * 2


def test_switching_customer_is_not_a_repeat(otp, chat):
    send(otp, chat)
    first, otp.customer = otp.customer, otp.customer + "X"
    send(otp, chat, "other@example.com")
    assert len(otp.ses.sent) == 2
    assert check(otp, chat, otp.ses.code)["customerId"] == first + "X"


def test_five_sends_an_hour_across_chats(otp):
    got = [send(otp, uuid.uuid4().hex)["status"] for _ in range(6)]
    assert got == ["SENT"] * 5 + ["LIMIT"]
    assert len(otp.ses.sent) == 5
    otp.clock += 3600
    assert send(otp, uuid.uuid4().hex)["status"] == "SENT"


def test_no_email_on_file(otp, chat):
    assert send(otp, chat, "") == {"status": "NO_EMAIL"}


def test_failed_email_leaves_no_code_and_logs_no_address(otp, chat, capsys):
    otp.ses.broken = True
    assert send(otp, chat) == {"status": "ERROR"}
    assert check(otp, chat, "123456") == {"status": "FAILED"}
    assert "john" not in capsys.readouterr().out


def test_code_never_logged(otp, chat, capsys):
    send(otp, chat)
    check(otp, chat, otp.ses.code)
    out = capsys.readouterr().out
    assert otp.ses.code not in out and "john" not in out


def test_simultaneous_guesses_get_three_tries(otp, chat):
    send(otp, chat)
    bad = wrong(otp)
    with ThreadPoolExecutor(20) as pool:
        got = [r["status"] for r in pool.map(lambda _: check(otp, chat, bad), range(20))]
    assert got.count("WRONG") == 2 and got.count("FAILED") == 18


def test_bad_events(otp):
    assert otp.handler({}, None) == {"status": "ERROR"}
    assert call(otp, "c", action="nope") == {"status": "ERROR"}
