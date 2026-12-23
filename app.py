"""FurnishFusion: a Flask furniture marketplace."""
import json
import os
import re
import secrets
import uuid
from datetime import datetime, timezone
from functools import wraps

import boto3
from flask import (Flask, abort, current_app, flash, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from store import DuplicateUser, DynamoStore, LocalStore, OutOfStock

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
MAX_QTY = 10


def secret_key(region):
    """All servers behind the load balancer must share one key, or logins break."""
    arn = os.getenv("SECRET_ARN")
    if arn:
        return boto3.client("secretsmanager", region_name=region).get_secret_value(SecretId=arn)["SecretString"]
    return os.getenv("SECRET_KEY") or secrets.token_hex(32)


def create_app(store=None):
    app = Flask(__name__)
    region = os.getenv("AWS_REGION", "ap-south-1")
    app.secret_key = secret_key(region)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
    if store is None:
        prefix = os.getenv("TABLE_PREFIX")
        store = DynamoStore(prefix, region) if prefix else LocalStore()
    bucket, function = os.getenv("S3_BUCKET"), os.getenv("ORDER_LAMBDA")
    s3 = boto3.client("s3", region_name=region, endpoint_url=f"https://s3.{region}.amazonaws.com") if bucket else None
    lambda_client = boto3.client("lambda", region_name=region) if function else None

    def image_url(name):
        if s3:
            return s3.generate_presigned_url(
                "get_object", Params={"Bucket": bucket, "Key": f"products/{name}"}, ExpiresIn=3600)
        return url_for("static", filename=f"images/{name}")

    def csrf_token():
        return session.setdefault("csrf", secrets.token_hex(16))

    app.jinja_env.globals.update(image_url=image_url, csrf_token=csrf_token)
    app.jinja_env.filters["inr"] = lambda n: f"₹{int(n):,}"

    @app.context_processor
    def cart_count():
        return {"cart_count": sum(session.get("cart", {}).values())}

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            if not secrets.compare_digest(sent.encode(), session.get("csrf", "").encode()) or not sent:
                abort(400, "Form expired. Go back, refresh the page and try again.")

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "email" not in session:
                flash("Please log in to continue.")
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped

    def cart_lines():
        lines = []
        for pid, qty in session.get("cart", {}).items():
            p = store.product(pid)
            if p:
                lines.append({"product": p, "qty": qty, "total": int(p["price"]) * qty})
        return lines, sum(line["total"] for line in lines)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/")
    def index():
        everything = store.products()
        q = request.args.get("q", "").strip()
        category, material = request.args.get("category", ""), request.args.get("material", "")
        max_price = request.args.get("max_price", type=int)
        sort = request.args.get("sort", "name")
        found = [p for p in everything
                 if q.lower() in f"{p['name']} {p['description']}".lower()
                 and category in ("", p["category"])
                 and material in ("", p["material"])
                 and (max_price is None or p["price"] <= max_price)]
        if sort in ("low", "high"):
            found.sort(key=lambda p: p["price"], reverse=sort == "high")
        else:
            found.sort(key=lambda p: p["name"])
        return render_template(
            "index.html", products=found, q=q, category=category, material=material,
            max_price=max_price, sort=sort,
            categories=sorted({p["category"] for p in everything}),
            materials=sorted({p["material"] for p in everything}))

    @app.get("/product/<pid>")
    def product(pid):
        return render_template("product.html", p=store.product(pid) or abort(404))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            if not name or not EMAIL.fullmatch(email) or len(password) < 8:
                flash("Enter your name, a valid email and a password of at least 8 characters.")
            else:
                try:
                    store.add_user({"email": email, "name": name,
                                    "password_hash": generate_password_hash(password)})
                    session.update(email=email, name=name)
                    return redirect(url_for("index"))
                except DuplicateUser:
                    flash("That email is already registered. Please log in.")
        return render_template("auth.html", mode="register")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            user = store.user(request.form.get("email", "").strip().lower() or "-")
            if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
                session.update(email=user["email"], name=user["name"])
                return redirect(url_for("cart") if session.get("cart") else url_for("index"))
            flash("Email or password is incorrect.")
        return render_template("auth.html", mode="login")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("index"))

    @app.get("/cart")
    def cart():
        lines, total = cart_lines()
        return render_template("cart.html", lines=lines, total=total)

    @app.post("/cart/<pid>")
    def update_cart(pid):
        p = store.product(pid) or abort(404)
        items = dict(session.get("cart", {}))
        qty = request.form.get("qty", 1, type=int)
        if request.form.get("action") == "add":
            qty = items.get(pid, 0) + max(qty, 1)
        allowed = min(MAX_QTY, int(p["stock"]))
        if qty > allowed:
            flash(f"Only {allowed} of {p['name']} can be ordered.")
            qty = allowed
        if qty > 0:
            items[pid] = qty
        else:
            items.pop(pid, None)
        session["cart"] = items
        return redirect(url_for("cart"))

    @app.route("/checkout", methods=["GET", "POST"])
    @login_required
    def checkout():
        lines, total = cart_lines()
        if not lines:
            return redirect(url_for("cart"))
        if request.method == "POST":
            address = request.form.get("address", "").strip()
            if len(address) < 10:
                flash("Enter your full delivery address.")
                return render_template("checkout.html", lines=lines, total=total)
            order = {
                "email": session["email"], "order_id": uuid.uuid4().hex[:10].upper(),
                "name": session["name"], "address": address, "total": total,
                "status": "Confirmed", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "items": [{"id": x["product"]["id"], "name": x["product"]["name"],
                           "price": int(x["product"]["price"]), "qty": x["qty"]} for x in lines]}
            try:
                store.place_order(order)
            except OutOfStock:
                flash("An item just went out of stock. Please check your cart.")
                return redirect(url_for("cart"))
            session.pop("cart", None)
            if lambda_client:
                try:  # The order is already saved, so an email problem must not fail it.
                    lambda_client.invoke(FunctionName=function, InvocationType="Event",
                                         Payload=json.dumps(order).encode())
                except Exception:
                    current_app.logger.exception("Could not queue email for %s", order["order_id"])
            flash(f"Order {order['order_id']} confirmed. Thank you!")
            return redirect(url_for("orders"))
        return render_template("checkout.html", lines=lines, total=total)

    @app.get("/orders")
    @login_required
    def orders():
        return render_template("orders.html", orders=store.orders(session["email"]))

    return app


if __name__ == "__main__":
    create_app().run(port=5001, debug=os.getenv("FLASK_DEBUG") == "1")
