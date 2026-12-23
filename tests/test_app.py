import importlib.util
import re
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import create_app
from seed import seed
from store import DynamoStore, LocalStore

REGION = "ap-south-1"


@pytest.fixture(params=["local", "dynamodb"])
def store(request, monkeypatch):
    if request.param == "local":
        yield LocalStore(path=None)
        return
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    with mock_aws():
        db = boto3.client("dynamodb", region_name=REGION)
        for name, keys in {"users": ["email"], "products": ["id"], "orders": ["email", "order_id"]}.items():
            db.create_table(TableName=f"ff-{name}", BillingMode="PAY_PER_REQUEST",
                            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in keys],
                            KeySchema=[{"AttributeName": k, "KeyType": t} for k, t in zip(keys, ["HASH", "RANGE"])])
        boto3.client("s3", region_name=REGION).create_bucket(
            Bucket="ff-assets", CreateBucketConfiguration={"LocationConstraint": REGION})
        seed("ff", "ff-assets", REGION)
        seed("ff", "ff-assets", REGION)
        yield DynamoStore("ff", REGION)


@pytest.fixture
def client(store):
    return create_app(store).test_client()


def post(client, url, **data):
    page = client.get("/login").text
    data["csrf"] = re.search(r'name="csrf" value="(\w+)"', page).group(1)
    return client.post(url, data=data, follow_redirects=True)


def register(client):
    return post(client, "/register", name="Asha", email="asha@example.com", password="furniture1")


def test_filters(client):
    page = client.get("/?category=Sofas&max_price=30000").text
    assert "Kochi Loveseat" in page and "Oslo" not in page and "Teak" not in page
    assert client.get("/?sort=low&q=chair").status_code == 200


def test_purchase(client, store):
    before = store.product("sofa-oslo")["stock"]
    register(client)
    post(client, "/cart/sofa-oslo", qty=2, action="add")
    page = post(client, "/checkout", address="12 MG Road, Bengaluru").text
    assert "confirmed" in page and "65,998" in page and "Oslo 3-Seater Sofa × 2" in page
    assert store.product("sofa-oslo")["stock"] == before - 2


def test_out_of_stock_saves_nothing(client, store):
    register(client)
    post(client, "/cart/bed-cloud", qty=5, action="add")
    post(client, "/cart/chair-arc", qty=1, action="add")
    item = {"id": "bed-cloud", "name": "x", "price": 1, "qty": 1}
    store.place_order({"email": "b@example.com", "order_id": "1", "created_at": "1", "items": [item]})
    assert "out of stock" in post(client, "/checkout", address="12 MG Road, Bengaluru").text
    assert store.orders("asha@example.com") == []
    assert store.product("chair-arc")["stock"] == 20


def test_login_rules(client):
    register(client)
    assert "already registered" in register(client).text
    post(client, "/logout")
    assert "incorrect" in post(client, "/login", email="asha@example.com", password="wrong").text
    assert "Log out" in post(client, "/login", email="asha@example.com", password="furniture1").text


def test_protection(client):
    assert client.post("/cart/sofa-oslo", data={"qty": 1}).status_code == 400
    assert client.get("/orders").status_code == 302
    assert client.get("/health").json == {"status": "ok"}
    assert client.get("/product/none").status_code == 404


def test_order_email(monkeypatch):
    spec = importlib.util.spec_from_file_location("order_email", ROOT / "lambda/order_email.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sent = {}

    class SES:
        def send_email(self, **kw):
            sent.update(kw)
            return {"MessageId": "1"}

    monkeypatch.setattr(mod.boto3, "client", lambda name: SES())
    monkeypatch.setenv("SENDER_EMAIL", "shop@example.com")
    mod.handler({"name": "Asha", "email": "a@example.com", "order_id": "A1", "address": "Road", "total": 200,
                 "items": [{"name": "Chair", "price": 100, "qty": 2}]}, None)
    assert "Chair x 2: Rs. 200" in sent["Message"]["Body"]["Text"]["Data"]
