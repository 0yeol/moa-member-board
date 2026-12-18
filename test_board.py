import os
import re
import unittest

os.environ["DATABASE_URL"] = "sqlite://"
os.environ.pop("RENDER", None)

from app import app, db, Member, Post


class BoardTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.other = app.test_client()
        with app.app_context():
            db.drop_all()
            db.create_all()

    def submit(self, client, path, data, token_page=None):
        response = client.get(token_page or path)
        token = re.search(rb'name="csrf_token" value="([^"]+)"', response.data).group(1).decode()
        return client.post(path, data={**data, "csrf_token": token})

    def register_and_login(self, client, username):
        password = "test-password-123"
        response = self.submit(client, "/register", {"username": username, "password": password, "confirm": password})
        self.assertEqual(response.location, "/login")
        response = self.submit(client, "/login", {"username": username, "password": password})
        self.assertEqual(response.location, "/posts")

    def test_member_board(self):
        for path in ["/", "/posts", "/posts/new", "/posts/1", "/posts/1/edit"]:
            self.assertEqual(self.client.get(path).location, "/login")
        self.register_and_login(self.client, "author")
        self.register_and_login(self.other, "reader")
        self.assertEqual(self.client.get("/").location, "/posts")
        self.assertEqual(self.other.get("/posts").status_code, 200)

        for number in range(11):
            response = self.submit(self.client, "/posts/new", {
                "title": f"게시글 {number}", "content": "검색할 내용", "author": "reader",
            })
            self.assertEqual(response.location, "/posts")
        with app.app_context():
            self.assertEqual(db.session.get(Post, 1).author, "author")
            self.assertNotEqual(db.session.get(Member, "author").password_hash, "test-password-123")

        state = "?page=2&q=게시글&mine=1"
        page = self.client.get("/posts" + state)
        self.assertIn("게시글 0".encode(), page.data)
        view = self.client.get("/posts/1" + state)
        self.assertIn(b"page=2", view.data)
        self.assertIn(b"mine=1", view.data)
        self.assertEqual(self.other.get("/posts/1").status_code, 200)
        self.assertEqual(self.client.get("/posts/1").status_code, 200)
        with app.app_context():
            self.assertEqual(db.session.get(Post, 1).views, 1)

        self.assertEqual(self.other.get("/posts/1/edit").status_code, 403)
        self.assertEqual(self.submit(self.other, "/posts/1/delete", {}, "/posts").status_code, 403)
        self.assertEqual(self.submit(self.other, "/posts/1/edit", {"title": "x", "content": "x"}, "/posts").status_code, 403)
        self.assertEqual(self.client.post("/posts/1/delete").status_code, 400)

        response = self.submit(self.client, "/posts/1/edit" + state, {"title": "게시글 수정", "content": "새 내용"})
        self.assertIn("page=2", response.location)
        self.assertIn("게시글 수정".encode(), self.client.get("/posts/1").data)
        response = self.submit(self.client, "/posts/1/delete" + state, {}, "/posts/1" + state)
        self.assertIn("page=2", response.location)
        self.assertEqual(self.client.get(response.location).status_code, 302)
        self.assertEqual(self.client.get("/posts/1").status_code, 404)
        self.assertIn("게시글이 없습니다".encode(), self.other.get("/posts?mine=1").data)
        self.assertEqual(self.submit(self.client, "/logout", {}, "/posts").location, "/login")
        self.assertEqual(self.client.get("/posts").location, "/login")


if __name__ == "__main__":
    unittest.main()
