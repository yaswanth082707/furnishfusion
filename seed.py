"""Load starter products into DynamoDB and images into S3. Safe to run again."""
import os
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from catalog import PRODUCTS


def seed(prefix, bucket, region):
    table = boto3.resource("dynamodb", region_name=region).Table(f"{prefix}-products")
    for p in PRODUCTS:
        try:  # Never overwrite, so live stock counts are kept.
            table.put_item(Item=p, ConditionExpression="attribute_not_exists(id)")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    s3 = boto3.client("s3", region_name=region)
    for f in (Path(__file__).parent / "static/images").glob("*.svg"):
        s3.upload_file(str(f), bucket, f"products/{f.name}", ExtraArgs={"ContentType": "image/svg+xml"})


if __name__ == "__main__":
    seed(os.environ["TABLE_PREFIX"], os.environ["S3_BUCKET"], os.getenv("AWS_REGION", "ap-south-1"))
    print("Products and images are ready.")
