"""Sends the order confirmation email through Amazon SES."""
import os

import boto3


def handler(order, context):
    lines = "\n".join(f"- {i['name']} x {i['qty']}: Rs. {i['price'] * i['qty']:,}" for i in order["items"])
    body = (f"Hi {order['name']},\n\nYour order {order['order_id']} is confirmed.\n\n{lines}\n\n"
            f"Total: Rs. {order['total']:,}\nDelivery to: {order['address']}\n\nFurnishFusion")
    result = boto3.client("ses").send_email(
        Source=os.environ["SENDER_EMAIL"],
        Destination={"ToAddresses": [order["email"]]},
        Message={"Subject": {"Data": f"FurnishFusion order {order['order_id']} confirmed"},
                 "Body": {"Text": {"Data": body}}})
    return result["MessageId"]
