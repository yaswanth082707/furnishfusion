# FurnishFusion

A furniture marketplace built with Flask and AWS: sign-up and login, catalog, filters, cart, checkout and order confirmation emails.

## Architecture

```
Browser -> Load Balancer -> EC2 Auto Scaling Group (Flask + Gunicorn)
                              |-> DynamoDB  users, products, orders
                              |-> S3        product images (private, signed links)
                              |-> Lambda -> SES  order confirmation email
```

IAM roles give EC2 and Lambda their access, so there are no AWS keys in the code.

## Run on your computer (no AWS needed)

Open this folder in VS Code or Antigravity, then in the terminal:

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5001. Data is saved in `local_data.json`. No email is sent in this mode.

Run the tests: `pip install -r requirements-dev.txt && pytest`

## Put it on GitHub

Create an empty **public** repo named `furnishfusion` in your own account, then:

```bash
git init -b main
git add .
git commit -m "FurnishFusion marketplace"
git remote add origin https://github.com/YOUR-NAME/furnishfusion.git
git push -u origin main
```

`app.py` must be at the top level of the repo, because EC2 clones it from there.

## Deploy on AWS

1. Open the AWS Console, choose your region, and go to **CloudFormation > Create stack > Upload a template file**.
2. Upload `infra/template.yaml`. Name the stack `furnishfusion` (lowercase).
3. Enter your GitHub repo address and your email. Choose the default VPC and two of its public subnets.
4. Tick the IAM acknowledgement and create the stack.
5. Open the email from AWS and click the verification link.
6. When the stack is complete, wait about 5 minutes, then open **WebsiteUrl** in the Outputs tab.

New SES accounts are in a sandbox: emails go only to verified addresses. For the demo, register in the shop with the same email you verified.

If the site shows 502 or 503 after 10 minutes, connect to the EC2 instance with Session Manager and read `/var/log/cloud-init-output.log`.

## Cost and clean-up

The load balancer, EC2, public IPv4 addresses and the secret can cost money while they exist. Stopping the EC2 instance is not enough: Auto Scaling starts a new one.

After the demo, empty the S3 bucket (its name is in Outputs), then delete the CloudFormation stack.

## Limits

This is a learning project. It takes no payments and uses HTTP. Add a domain, an ACM certificate and HTTPS before real use.
