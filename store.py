"""Data access. LocalStore needs no AWS; DynamoStore uses three DynamoDB tables."""
import json
import os
import threading

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from catalog import PRODUCTS


class DuplicateUser(Exception):
    pass


class OutOfStock(Exception):
    pass


class LocalStore:
    def __init__(self, path="local_data.json"):
        self.path = path
        self.lock = threading.Lock()
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        else:
            self.data = {"users": {}, "orders": {}, "products": {p["id"]: dict(p) for p in PRODUCTS}}

    def _save(self):
        if self.path:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)

    def products(self):
        return [dict(p) for p in self.data["products"].values()]

    def product(self, product_id):
        p = self.data["products"].get(product_id)
        return dict(p) if p else None

    def user(self, email):
        return self.data["users"].get(email)

    def add_user(self, user):
        with self.lock:
            if user["email"] in self.data["users"]:
                raise DuplicateUser
            self.data["users"][user["email"]] = user
            self._save()

    def place_order(self, order):
        with self.lock:
            products = self.data["products"]
            if any(products[i["id"]]["stock"] < i["qty"] for i in order["items"]):
                raise OutOfStock
            for i in order["items"]:
                products[i["id"]]["stock"] -= i["qty"]
            self.data["orders"].setdefault(order["email"], []).append(order)
            self._save()

    def orders(self, email):
        return sorted(self.data["orders"].get(email, []), key=lambda o: o["created_at"], reverse=True)


class DynamoStore:
    def __init__(self, prefix, region):
        self.db = boto3.resource("dynamodb", region_name=region)
        self.t_users = self.db.Table(f"{prefix}-users")
        self.t_products = self.db.Table(f"{prefix}-products")
        self.t_orders = self.db.Table(f"{prefix}-orders")

    def products(self):
        items, kwargs = [], {}
        while True:
            page = self.t_products.scan(**kwargs)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def product(self, product_id):
        return self.t_products.get_item(Key={"id": product_id}).get("Item")

    def user(self, email):
        return self.t_users.get_item(Key={"email": email}).get("Item")

    def add_user(self, user):
        try:
            self.t_users.put_item(Item=user, ConditionExpression="attribute_not_exists(email)")
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise DuplicateUser from e
            raise

    def place_order(self, order):
        """Reduce stock and save the order together: both happen, or neither does."""
        actions = [
            {"Update": {
                "TableName": self.t_products.name,
                "Key": {"id": i["id"]},
                "UpdateExpression": "SET stock = stock - :q",
                "ConditionExpression": "stock >= :q",
                "ExpressionAttributeValues": {":q": i["qty"]},
            }}
            for i in order["items"]
        ]
        actions.append({"Put": {"TableName": self.t_orders.name, "Item": order}})
        try:
            self.db.meta.client.transact_write_items(TransactItems=actions)
        except ClientError as e:
            reasons = e.response.get("CancellationReasons", [])
            if any(r.get("Code") == "ConditionalCheckFailed" for r in reasons):
                raise OutOfStock from e
            raise

    def orders(self, email):
        items, kwargs = [], {"KeyConditionExpression": Key("email").eq(email)}
        while True:
            page = self.t_orders.query(**kwargs)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                return sorted(items, key=lambda o: o["created_at"], reverse=True)
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
