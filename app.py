import os
import re
import secrets
from datetime import datetime, timezone, timedelta
from functools import wraps

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash


app = Flask(__name__)
database_url = os.environ.get("DATABASE_URL", "sqlite:///board.db")
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SQLALCHEMY_DATABASE_URI=database_url,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
    MAX_CONTENT_LENGTH=128 * 1024,
)
db = SQLAlchemy(app)
csrf = CSRFProtect(app)


class Member(db.Model):
    username = db.Column(db.String(24), primary_key=True)
    password_hash = db.Column(db.String(255), nullable=False)


class Post(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    content = db.Column(db.Text, nullable=False)
    author = db.Column(db.String(24), db.ForeignKey("member.username"), nullable=False, index=True)
    views = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime(timezone=True))


@app.template_filter("kst")
def korean_time(value, pattern="%Y.%m.%d"):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone(timedelta(hours=9))).strftime(pattern)


@app.before_request
def load_member():
    username = session.get("username")
    g.member = db.session.get(Member, username) if username else None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.member is None:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def list_state():
    return {
        "page": max(1, request.args.get("page", 1, type=int)),
        "q": request.args.get("q", "").strip()[:100],
        "mine": request.args.get("mine") == "1",
    }


def list_url(state):
    return url_for("posts", page=state["page"], q=state["q"], mine="1" if state["mine"] else "0")


def owner_post(post_id):
    post = db.get_or_404(Post, post_id)
    if post.author != g.member.username:
        abort(403)
    return post


@app.get("/")
def index():
    return redirect(url_for("posts" if g.member else "login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.member:
        return redirect(url_for("posts"))
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        if not re.fullmatch(r"[a-z0-9_]{3,24}", username):
            flash("아이디는 영문, 숫자, 밑줄(_)을 사용해 3~24자로 입력해 주세요.", "error")
        elif not 8 <= len(password) <= 128:
            flash("비밀번호는 8~128자로 입력해 주세요.", "error")
        elif password != request.form.get("confirm"):
            flash("비밀번호 확인이 일치하지 않습니다.", "error")
        else:
            db.session.add(Member(username=username, password_hash=generate_password_hash(password)))
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash("이미 사용 중인 아이디입니다.", "error")
            else:
                flash("회원가입이 완료되었습니다. 로그인해 주세요.", "success")
                return redirect(url_for("login"))
    return render_template("auth.html", registering=True, username=username)


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.member:
        return redirect(url_for("posts"))
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        member = db.session.get(Member, username) if len(username) <= 24 else None
        if member and len(password) <= 128 and check_password_hash(member.password_hash, password):
            session.clear()
            session["username"] = member.username
            return redirect(url_for("posts"))
        flash("아이디 또는 비밀번호를 확인해 주세요.", "error")
    return render_template("auth.html", registering=False, username=username)


@app.post("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/posts")
@login_required
def posts():
    state = list_state()
    query = db.select(Post)
    if state["q"]:
        query = query.where(or_(Post.title.icontains(state["q"], autoescape=True),
                                Post.content.icontains(state["q"], autoescape=True)))
    if state["mine"]:
        query = query.where(Post.author == g.member.username)
    query = query.order_by(Post.id.desc())
    pagination = db.paginate(query, page=state["page"], per_page=10, error_out=False)
    if state["page"] > max(1, pagination.pages):
        state["page"] = max(1, pagination.pages)
        return redirect(list_url(state))
    return render_template("posts.html", pagination=pagination, state=state)


@app.get("/posts/<int:post_id>")
@login_required
def detail(post_id):
    post = db.get_or_404(Post, post_id)
    if post.author != g.member.username:
        db.session.execute(update(Post).where(Post.id == post_id).values(views=Post.views + 1))
        db.session.commit()
        db.session.refresh(post)
    return render_template("detail.html", post=post, state=list_state())


@app.route("/posts/new", methods=["GET", "POST"])
@app.route("/posts/<int:post_id>/edit", methods=["GET", "POST"])
@login_required
def write(post_id=None):
    post = owner_post(post_id) if post_id is not None else None
    title = post.title if post else ""
    content = post.content if post else ""
    state = list_state()
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()
        if not 1 <= len(title) <= 100 or not 1 <= len(content) <= 10000:
            flash("제목은 1~100자, 내용은 1~10,000자로 입력해 주세요.", "error")
        else:
            if post:
                post.title = title
                post.content = content
                post.updated_at = datetime.now(timezone.utc)
            else:
                db.session.add(Post(title=title, content=content, author=g.member.username))
            db.session.commit()
            flash("게시글이 수정되었습니다." if post else "게시글이 등록되었습니다.", "success")
            return redirect(list_url(state) if post else url_for("posts"))
    return render_template("write.html", post=post, title=title, content=content, state=state)


@app.post("/posts/<int:post_id>/delete")
@login_required
def delete(post_id):
    post = owner_post(post_id)
    db.session.delete(post)
    db.session.commit()
    flash("게시글이 삭제되었습니다.", "success")
    return redirect(list_url(list_state()))


@app.errorhandler(403)
@app.errorhandler(404)
def error_page(error):
    message = "작성자만 수정하거나 삭제할 수 있습니다." if error.code == 403 else "요청하신 페이지를 찾을 수 없습니다."
    return render_template("error.html", code=error.code, message=message), error.code


@app.get("/health")
def health():
    return "ok"


app.jinja_env.globals["list_url"] = list_url
with app.app_context():
    db.create_all()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
