"""Initialize the development S3 bucket once the S3 service accepts requests."""

import os
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError

client = boto3.client(
    "s3",
    endpoint_url=os.environ["S3_ENDPOINT_URL"],
    config=Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 1}),
)
bucket = os.environ["S3_BUCKET"]
deadline = time.monotonic() + 90
while True:
    try:
        if bucket not in [item["Name"] for item in client.list_buckets()["Buckets"]]:
            client.create_bucket(Bucket=bucket)
        client.head_bucket(Bucket=bucket)
        break
    except (ClientError, EndpointConnectionError):
        if time.monotonic() >= deadline:
            raise
        time.sleep(2)
