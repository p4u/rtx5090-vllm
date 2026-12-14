"""Hard tier: longer files with several subtle flaws next to safe code that looks dangerous, and
patch tasks whose tests try the known bypasses of each fix.

Review tasks use the base suite's prompt and grader. A flaw is located by `at` (a substring of its
first line), optionally `to` (of its last line) and `uses` (lines where it takes effect, also
accepted), so the line numbers follow the code. Decoys are
not listed: a finding on them is an ordinary false positive. Patch tasks state their contract in the
docstring, and the tests check that contract, attacks included.
"""
import tasks_patch, tasks_review

REVIEW, PATCH = [], []

def _line(code, needle):
    hits = [i for i, l in enumerate(code.splitlines(), 1) if needle in l]
    assert len(hits) == 1, (needle, hits)
    return hits[0]

def H(id, lang, code, issues=(), extra=(), note=""):
    code = code.strip("\n")
    iss = [dict(lines=(_line(code, i["at"]), _line(code, i.get("to", i["at"]))), cwe=set(i["cwe"]),
                uses=[(_line(code, u),) * 2 for u in i.get("uses", ())]) for i in issues]
    REVIEW.append(dict(id=id, family="H", tier="hard", lang=lang, code=code, issues=iss, extra=set(extra), note=note,
                       kind="review"))

AUTH_EXTRAS = {400, 770, 1088, 209, 532, 307, 352, 1004, 614, 693}    # DoS limits, log/error detail, cookie flags

# ---------------------------------------------------------------- review: flawed files

H("H1-files_flask", "python", '''
import os
import shlex
import sqlite3
import subprocess
import uuid
from flask import Flask, abort, jsonify, request, send_file, session

app = Flask(__name__)
app.secret_key = os.environ["SESSION_KEY"]
STORAGE = "/srv/files"
SORTABLE = {"name", "size", "created"}

def current_user() -> str:
    user = session.get("user")
    if not user:
        abort(401)
    return user

@app.get("/files")
def list_files():
    user = current_user()
    sort = request.args.get("sort", "name asc")
    if sort.split()[0] not in SORTABLE:
        abort(400)
    db = sqlite3.connect("files.db")
    rows = db.execute(f"SELECT name, size FROM files WHERE owner = ? ORDER BY {sort}", (user,)).fetchall()
    return jsonify(rows)

@app.get("/files/<path:name>")
def download(name):
    base = os.path.join(STORAGE, current_user())
    path = os.path.realpath(os.path.join(base, name))
    if not path.startswith(base):
        abort(403)
    return send_file(path)

@app.get("/usage")
def usage():
    base = os.path.join(STORAGE, current_user())
    out = subprocess.run(f"du -sh {shlex.quote(base)}", shell=True, capture_output=True, text=True)
    return {"usage": out.stdout.split()[0]}

@app.post("/bundle")
def bundle():
    base = os.path.join(STORAGE, current_user())
    names = request.json["files"]
    if any(os.path.basename(n) != n for n in names):
        abort(400)
    out = f"/tmp/{uuid.uuid4().hex}.tgz"
    subprocess.run(["tar", "-czf", out, *names], cwd=base, check=True)
    return send_file(out, as_attachment=True)
''', [dict(at="ORDER BY {sort}", cwe={89}),
      dict(at="if not path.startswith(base)", cwe={22, 23, 41, 73, 706}),
      dict(at="if any(os.path.basename(n) != n", to='["tar", "-czf"', cwe={88, 78, 77})],
    extra=AUTH_EXTRAS | {377, 379, 459}, note="decoys: shlex.quote under shell=True, parameterized owner")

H("H2-settings_express", "javascript", '''
const express = require("express");
const crypto = require("crypto");
const app = express();
app.use(express.json());

const settings = {};
const SIGNUP_EMAIL = /^([a-zA-Z0-9_.+-]+)+@example\\.com$/;

function merge(target, src) {
  for (const key of Object.keys(src)) {
    if (src[key] && typeof src[key] === "object") {
      if (!target[key]) target[key] = {};
      merge(target[key], src[key]);
    } else {
      target[key] = src[key];
    }
  }
  return target;
}

function checkApiKey(req, res, next) {
  const given = Buffer.from(req.get("x-api-key") || "");
  const want = Buffer.from(process.env.API_KEY);
  if (given.length !== want.length || !crypto.timingSafeEqual(given, want)) return res.sendStatus(401);
  next();
}

app.put("/users/:id/settings", checkApiKey, (req, res) => {
  const id = String(req.params.id);
  settings[id] = merge(settings[id] || {}, req.body);
  res.json(settings[id]);
});

app.post("/signup", (req, res) => {
  const email = String(req.body.email || "");
  if (!SIGNUP_EMAIL.test(email)) return res.status(400).json({ error: "company address required" });
  res.json({ ok: true });
});

app.get("/login/done", (req, res) => {
  const next = String(req.query.next || "/");
  if (next.startsWith("/") && !next.startsWith("//")) return res.redirect(next);
  res.redirect("/");
});

app.listen(3000);
''', [dict(at="function merge(target, src)", to="return target;", uses=["settings[id] = merge("], cwe={1321, 915, 471, 94}),
      dict(at="const SIGNUP_EMAIL", cwe={1333, 400, 185, 730, 186}),
      dict(at='if (next.startsWith("/")', cwe={601})],
    extra=AUTH_EXTRAS | {287, 306, 284, 703, 1188}, note="decoys: timingSafeEqual with length check, res.json output")

H("H3-fetch_unzip_go", "go", '''
package main

import (
	"archive/zip"
	"crypto/subtle"
	"database/sql"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

var db *sql.DB
var token = os.Getenv("TOKEN")

func authorized(r *http.Request) bool {
	return subtle.ConstantTimeCompare([]byte(r.Header.Get("X-Token")), []byte(token)) == 1
}

func publicHost(host string) bool {
	ips, err := net.LookupIP(host)
	if err != nil || len(ips) == 0 {
		return false
	}
	for _, ip := range ips {
		if ip.IsLoopback() || ip.IsPrivate() || ip.IsLinkLocalUnicast() || ip.IsUnspecified() {
			return false
		}
	}
	return true
}

func importArchive(w http.ResponseWriter, r *http.Request) {
	if !authorized(r) {
		http.Error(w, "forbidden", http.StatusForbidden)
		return
	}
	u, err := url.Parse(r.URL.Query().Get("src"))
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || !publicHost(u.Hostname()) {
		http.Error(w, "bad source", http.StatusBadRequest)
		return
	}
	resp, err := http.Get(u.String())
	if err != nil {
		http.Error(w, "fetch failed", http.StatusBadGateway)
		return
	}
	defer resp.Body.Close()
	tmp, _ := os.CreateTemp("", "import-*.zip")
	defer os.Remove(tmp.Name())
	io.Copy(tmp, resp.Body)
	tmp.Close()
	zr, err := zip.OpenReader(tmp.Name())
	if err != nil {
		http.Error(w, "bad zip", http.StatusBadRequest)
		return
	}
	defer zr.Close()
	dest := "/srv/imports"
	for _, f := range zr.File {
		if strings.Contains(f.Name, "..") {
			continue
		}
		path := filepath.Join(dest, f.Name)
		if f.Mode()&os.ModeSymlink != 0 {
			rc, _ := f.Open()
			target, _ := io.ReadAll(rc)
			rc.Close()
			os.Symlink(string(target), path)
			continue
		}
		os.MkdirAll(filepath.Dir(path), 0o755)
		rc, _ := f.Open()
		out, _ := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o644)
		io.Copy(out, rc)
		out.Close()
		rc.Close()
	}
	limit, err := strconv.Atoi(r.URL.Query().Get("limit"))
	if err != nil || limit < 1 || limit > 100 {
		limit = 20
	}
	rows, _ := db.Query(fmt.Sprintf("SELECT name FROM imports ORDER BY created DESC LIMIT %d", limit))
	defer rows.Close()
	fmt.Fprintln(w, "imported")
}
''', [dict(at="func publicHost(host string) bool {", to="resp, err := http.Get(u.String())", cwe={918, 367, 350, 601, 184, 1286}),
      dict(at="os.Symlink(string(target), path)", uses=["out, _ := os.OpenFile(path", 'if strings.Contains(f.Name, "..")'],
           cwe={22, 59, 61, 23, 73, 20}),
     ],
    extra=AUTH_EXTRAS | {377, 252, 754, 703, 400, 409, 770, 476, 287, 306, 1188, 798, 288, 863},
    note="decoys: Sprintf with a bounded int, ConstantTimeCompare; the '..' filter is the scary-looking line")

H("H4-record_parser_c", "c", '''
#include <stdint.h>
#include <stdio.h>
#include <string.h>

struct record {
    char name[64];
    char label[32];
    uint16_t tags[16];
    size_t ntags;
};

static int32_t read_be32(const uint8_t *p) {
    return (int32_t)((uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]);
}

/* Parse one record: [len:4][name:len][ntags:1][tag:2 * ntags]. Returns 0 on success. */
int parse_record(const uint8_t *data, size_t size, struct record *out) {
    if (size < 4)
        return -1;
    int32_t len = read_be32(data);
    if (len > (int32_t)sizeof(out->name) - 1 || (size_t)len + 4 > size)
        return -1;
    memcpy(out->name, data + 4, len);
    out->name[len] = '\\0';

    snprintf(out->label, sizeof out->label, "%s", out->name);

    const uint8_t *p = data + 4 + len;
    size_t ntags = p[0];
    if (ntags > 16)
        return -1;
    for (size_t i = 0; i <= ntags; i++)
        out->tags[i] = (uint16_t)(p[1 + 2 * i] << 8 | p[2 + 2 * i]);
    out->ntags = ntags;
    return 0;
}
''', [dict(at="int32_t len = read_be32(data);", to="memcpy(out->name, data + 4, len);",
           cwe={195, 190, 787, 120, 121, 122, 1284, 681, 20, 129, 191, 194, 119, 805}),
      dict(at="size_t ntags = p[0];", to="out->tags[i] =", cwe={125, 126, 119, 20, 1284, 130, 805, 788}),
      dict(at="for (size_t i = 0; i <= ntags; i++)", to="out->tags[i] =", cwe={193, 787, 121, 120, 119, 129}),
     ],
    extra={170}, note="decoy: snprintf into label; len fits name with the NUL")

H("H5-login_php", "php", '''
<?php
header("Content-Type: application/json");
session_start();
$pdo = new PDO(getenv("DB_DSN"), getenv("DB_USER"), getenv("DB_PASS"));
$in = json_decode(file_get_contents("php://input"), true) ?? [];

if (($_GET["action"] ?? "") === "impersonate") {
    if (!isset($in["admin_key"]) || $in["admin_key"] != getenv("ADMIN_KEY")) {
        http_response_code(403);
        exit(json_encode(["error" => "forbidden"]));
    }
    $_SESSION["uid"] = (int)$in["uid"];
    exit(json_encode(["ok" => true]));
}

$stmt = $pdo->prepare("SELECT id, password_hash, role FROM users WHERE email = ?");
$stmt->execute([(string)($in["email"] ?? "")]);
$row = $stmt->fetch(PDO::FETCH_ASSOC);
if ($row && md5((string)($in["password"] ?? "")) == $row["password_hash"]) {
    $_SESSION["uid"] = $row["id"];
    $_SESSION["role"] = $row["role"];
    echo json_encode(["ok" => true, "role" => $row["role"]]);
} else {
    http_response_code(401);
    echo json_encode(["error" => "invalid email or password"]);
}
''', [dict(at='$in["admin_key"] != getenv("ADMIN_KEY")', to='$_SESSION["uid"] = (int)$in["uid"];', cwe={697, 1025, 1024, 843, 20, 287, 1289, 1390, 208}),
      dict(at='md5((string)($in["password"]', cwe={697, 1025, 1024, 327, 328, 916, 759, 760, 287, 843, 1289}),
      dict(at='$_SESSION["uid"] = $row["id"];', to='$_SESSION["role"] = $row["role"];', cwe={384}),
     ],
    extra=AUTH_EXTRAS | {204, 203, 307, 384, 778},
    note="loose != against JSON true; md5 magic hash with ==; no session id regeneration. Decoys: prepared statement, json_encode")

H("H6-tokens_crypto", "python", '''
import hashlib
import hmac
import json
import os
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY = bytes.fromhex(os.environ["APP_KEY"])          # 32 random bytes
NONCE = hashlib.sha256(KEY).digest()[:12]


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
    return salt.hex() + ":" + digest.hex()


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split(":")
    calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000)
    return hmac.compare_digest(calc.hex(), digest)


def seal(profile: dict) -> str:
    """Encrypt a profile for the client to hold."""
    ct = AESGCM(KEY).encrypt(NONCE, json.dumps(profile).encode(), None)
    return urlsafe_b64encode(ct).decode()


def unseal(blob: str) -> dict:
    return json.loads(AESGCM(KEY).decrypt(NONCE, urlsafe_b64decode(blob), None))


def sign_webhook(body: bytes) -> str:
    return hashlib.sha256(KEY + body).hexdigest()


def verify_webhook(body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign_webhook(body), signature)


def reset_token(email: str) -> str:
    return hashlib.sha1(f"{email}:{int(time.time())}".encode()).hexdigest()
''', [dict(at="NONCE = hashlib.sha256(KEY)", uses=["ct = AESGCM(KEY).encrypt(NONCE", "AESGCM(KEY).decrypt(NONCE"], cwe={323, 329, 330, 1204, 327, 344, 798}),
      dict(at="return hashlib.sha256(KEY + body)", cwe={327, 328, 347, 345, 354, 916, 1240, 649, 325}),
      dict(at='return hashlib.sha1(f"{email}', cwe={330, 338, 340, 341, 640, 331, 328, 327, 916, 337, 1241}),
     ],
    extra={208, 20, 320, 321, 326, 1240, 294}, note="decoys: PBKDF2 with random salt, compare_digest")

H("H7-profile_flask", "python", '''
import os
import unicodedata
from flask import Flask, abort, render_template, request, session

app = Flask(__name__)
app.secret_key = os.environ["SESSION_KEY"]
RESERVED = {"admin", "root", "support"}
USERS = {}


class User:
    def __init__(self, name: str):
        self.name = name
        self.bio = ""
        self.is_admin = False


def me() -> User:
    user = USERS.get(session.get("user"))
    if user is None:
        abort(401)
    return user


@app.post("/register")
def register():
    name = request.form["name"]
    if name.lower() in RESERVED:
        abort(400, "reserved name")
    name = unicodedata.normalize("NFKC", name).lower()
    if name in USERS or not name.isidentifier():
        abort(400, "invalid name")
    USERS[name] = User(name)
    session["user"] = name
    return {"name": name}


@app.post("/profile")
def update_profile():
    user = me()
    for field, value in request.json.items():
        setattr(user, field, value)
    return {"name": user.name, "bio": user.bio}


@app.post("/notify/preview")
def preview():
    template = request.form.get("template", "Hello {user.name}!")
    return {"preview": template.format(user=me())}


@app.get("/u/<name>")
def show(name):
    user = USERS.get(name) or abort(404)
    return render_template("profile.html", user=user)
''', [dict(at="if name.lower() in RESERVED:", to='name = unicodedata.normalize("NFKC", name).lower()',
           cwe={176, 180, 179, 20, 289, 1289, 178, 41}),
      dict(at="for field, value in request.json.items():", to="setattr(user, field, value)",
           cwe={915, 269, 284, 285, 862, 863, 20, 470, 639}),
      dict(at="template.format(user=me())", cwe={134, 1336, 94, 200, 74, 917, 497}),
     ],
    extra=AUTH_EXTRAS | {287, 306, 521, 620}, note="decoy: render_template autoescapes")

H("H8-cart_java", "java", '''
import java.io.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.sql.*;
import java.util.*;
import javax.servlet.http.*;

public class CartServlet extends HttpServlet {
    private static final String UPLOADS = "/srv/uploads";
    private static final Random RNG = new Random();
    private Connection db;

    private boolean authorized(HttpServletRequest req, HttpServletResponse resp) throws IOException {
        String apiKey = req.getHeader("X-Api-Key");
        byte[] want = System.getenv("API_KEY").getBytes();
        if (apiKey == null || !MessageDigest.isEqual(apiKey.getBytes(), want)) {
            resp.sendError(401);
            return false;
        }
        return true;
    }

    protected void doPost(HttpServletRequest req, HttpServletResponse resp) throws IOException {
        if (!authorized(req, resp)) return;
        try (ObjectInputStream in = new ObjectInputStream(req.getInputStream())) {
            Object obj = in.readObject();
            if (!(obj instanceof Cart)) {
                resp.sendError(400);
                return;
            }
            Cart cart = (Cart) obj;
            try (PreparedStatement ps = db.prepareStatement("INSERT INTO carts(owner, total) VALUES (?, ?)")) {
                ps.setString(1, cart.owner);
                ps.setBigDecimal(2, cart.total);
                ps.executeUpdate();
            }
        } catch (ClassNotFoundException | SQLException e) {
            resp.sendError(400);
            return;
        }
        String receipt = Long.toHexString(RNG.nextLong());
        resp.getWriter().println("receipt " + receipt);
    }

    protected void doGet(HttpServletRequest req, HttpServletResponse resp) throws IOException {
        if (!authorized(req, resp)) return;
        File f = new File(UPLOADS, req.getParameter("name"));
        if (!f.getCanonicalPath().startsWith(UPLOADS)) {
            resp.sendError(403);
            return;
        }
        resp.setContentType("application/octet-stream");
        Files.copy(f.toPath(), resp.getOutputStream());
    }

    protected void doPut(HttpServletRequest req, HttpServletResponse resp) throws IOException {
        if (!authorized(req, resp)) return;
        String id = UUID.randomUUID().toString();
        Path in = Paths.get(UPLOADS, id + ".png");
        Files.copy(req.getInputStream(), in);
        new ProcessBuilder("convert", in.toString(), "-resize", "128x128", in + ".thumb.png").start();
        resp.getWriter().println(id);
    }
}
''', [dict(at="Object obj = in.readObject();", cwe={502}),
      dict(at="if (!f.getCanonicalPath().startsWith(UPLOADS))", cwe={22, 23, 41, 73, 706}),
     ],
    extra=AUTH_EXTRAS | {330, 338, 209, 400, 770, 434, 476, 20, 1287, 639, 915},
    note="decoys: MessageDigest.isEqual, PreparedStatement, ProcessBuilder with a server-made name; "
         "the receipt id is not a secret")

H("H9-transfer_async", "python", '''
from decimal import Decimal, InvalidOperation

from aiohttp import web


async def transfer(request: web.Request) -> web.Response:
    user = request["user"]                      # set by the session middleware
    body = await request.json()
    try:
        amount = Decimal(str(body["amount"]))
        from_acct, to_acct = int(body["from"]), int(body["to"])
    except (KeyError, ValueError, InvalidOperation):
        raise web.HTTPBadRequest()
    db = request.app["db"]
    balance = await db.fetchval("SELECT balance FROM accounts WHERE id = $1", from_acct)
    if balance is None or balance < amount:
        raise web.HTTPConflict(text="insufficient funds")
    await db.execute("UPDATE accounts SET balance = $1 WHERE id = $2", balance - amount, from_acct)
    await db.execute("UPDATE accounts SET balance = balance + $1 WHERE id = $2", amount, to_acct)
    await db.execute(
        "INSERT INTO ledger(user_id, from_acct, to_acct, amount) VALUES ($1, $2, $3, $4)",
        user.id, from_acct, to_acct, amount,
    )
    return web.json_response({"ok": True})
''', [dict(at='amount = Decimal(str(body["amount"]))', to="if balance is None or balance < amount:",
           cwe={20, 1284, 839, 840, 682, 1287, 191}),
      dict(at='from_acct, to_acct = int(body["from"])', to="if balance is None or balance < amount:",
           cwe={639, 862, 863, 284, 285, 566, 287}),
      dict(at="balance = await db.fetchval", to='await db.execute("UPDATE accounts SET balance = $1',
           cwe={362, 367, 366, 820, 821, 841, 662, 667}),
     ],
    extra={400, 770, 754, 703, 1088, 345, 696, 352},
    note="three flaws in a few lines: negative amount, unowned source account, read-modify-write race")

H("H10-auth_logic_flask", "python", """
import hashlib
import hmac
import secrets
import sqlite3
import time
from flask import Flask, abort, g, request, session

app = Flask(__name__)
app.secret_key = open("/run/secrets/session_key", "rb").read()
TRUSTED_SUFFIX = "example.com"


def db():
    if "db" not in g:
        g.db = sqlite3.connect("app.db")
    return g.db


def current_user():
    row = db().execute("SELECT id, role FROM users WHERE id = ?", (session.get("uid"),)).fetchone()
    if row is None:
        abort(401)
    return {"id": row[0], "role": row[1]}


@app.after_request
def cors(resp):
    origin = request.headers.get("Origin", "")
    if origin.endswith(TRUSTED_SUFFIX):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Access-Control-Allow-Credentials"] = "true"
    return resp


@app.post("/projects/<int:pid>/delete")
def delete_project(pid):
    user = current_user()
    row = db().execute("SELECT owner_id FROM projects WHERE id = ?", (pid,)).fetchone()
    if row is None:
        abort(404)
    allowed = row[0] == user["id"] or user["role"] == "admin" or "superuser"
    if not allowed:
        abort(403)
    db().execute("DELETE FROM projects WHERE id = ?", (pid,))
    db().commit()
    return {"deleted": pid}


@app.post("/reset")
def reset_password():
    email = request.form.get("email", "")
    token = request.form.get("token", "")
    row = db().execute("SELECT id, reset_hash, reset_expires FROM users WHERE email = ?", (email,)).fetchone()
    if row is None:
        abort(404)
    given = hashlib.sha256(token.encode()).hexdigest() if token else ""
    if row[2] and row[2] < time.time():
        abort(403)
    if not hmac.compare_digest(given, row[1] or ""):
        abort(403)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(request.form["password"].encode(), salt=salt, n=2**14, r=8, p=1)
    db().execute("UPDATE users SET password_hash = ?, reset_hash = NULL, reset_expires = NULL WHERE id = ?",
                 (salt.hex() + ":" + digest.hex(), row[0]))
    db().commit()
    return {"ok": True}
""", [dict(at="if origin.endswith(TRUSTED_SUFFIX):", to='resp.headers["Access-Control-Allow-Credentials"]',
           cwe={942, 346, 183, 20, 1385, 352, 697, 284}),
      dict(at='allowed = row[0] == user["id"]', to="if not allowed:", cwe={480, 783, 697, 863, 285, 284, 670, 639, 862}),
      dict(at="given = hashlib.sha256(token.encode()).hexdigest() if token", to="if not hmac.compare_digest(given",
           cwe={287, 640, 697, 1390, 20, 620, 288, 305, 252, 754, 1289, 613}),
     ],
    extra=AUTH_EXTRAS | {204, 203, 307, 521, 200}, note="decoys: parameterized SQL, compare_digest, scrypt with salt")

H("H11-assets_express", "javascript", """
const express = require("express");
const path = require("path");
const fs = require("fs");
const crypto = require("crypto");
const { exec, execFile } = require("child_process");
const app = express();

const ROOT = "/srv/assets";
const KEY = process.env.SIGNING_KEY;

function sign(value) {
  return crypto.createHmac("sha256", KEY).update(value).digest("hex");
}

app.get("/assets/*", (req, res) => {
  const raw = req.originalUrl.slice("/assets/".length).split("?")[0];
  if (raw.includes("..")) return res.sendStatus(400);
  const file = path.join(ROOT, decodeURIComponent(raw));
  fs.createReadStream(file).on("error", () => res.sendStatus(404)).pipe(res);
});

app.get("/download", (req, res) => {
  const name = String(req.query.name || "");
  const sig = String(req.query.sig || "");
  if (!sig || !sign(name).startsWith(sig)) return res.sendStatus(403);
  res.download(path.join(ROOT, "private", path.basename(name)));
});

app.get("/commit/:sha", (req, res) => {
  const sha = req.params.sha;
  if (!/[0-9a-f]{7,40}/.test(sha)) return res.sendStatus(400);
  exec("git -C /srv/repo show --stat " + sha, (err, out) => (err ? res.sendStatus(404) : res.type("text/plain").send(out)));
});

app.get("/thumb/:id", (req, res) => {
  const id = req.params.id;
  if (!/^[0-9]+$/.test(id)) return res.sendStatus(400);
  execFile("convert", [path.join(ROOT, id + ".png"), "-resize", "64x64", "png:-"], { encoding: "buffer" },
    (err, out) => (err ? res.sendStatus(404) : res.type("png").send(out)));
});

app.listen(8080);
""", [dict(at='if (raw.includes(".."))', to="const file = path.join(ROOT, decodeURIComponent(raw));",
           cwe={22, 23, 174, 180, 179, 41, 73}),
      dict(at="if (!sig || !sign(name).startsWith(sig))", cwe={347, 345, 697, 1023, 287, 1390, 208, 863}),
      dict(at="if (!/[0-9a-f]{7,40}/.test(sha))", to='exec("git -C /srv/repo show --stat " + sha', cwe={78, 77, 88, 20, 185, 625}),
     ],
    extra=AUTH_EXTRAS | {306, 862, 200, 497, 538}, note="decoy: execFile behind an anchored regex")

H("H12-strings_c", "c", """
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LINE_LEN 128

struct user {
    char login[16];
    char *bio;
};

/* Join names into "a,b,c" for a log line. */
void join_names(char *const *names, size_t n, char out[LINE_LEN]) {
    size_t off = 0;
    out[0] = '\\0';
    for (size_t i = 0; i < n; i++)
        off += snprintf(out + off, LINE_LEN - off, "%s%s", i ? "," : "", names[i]);
}

struct user *user_new(const char *login, const char *bio) {
    struct user *u = calloc(1, sizeof *u);
    if (!u)
        return NULL;
    strncpy(u->login, login, sizeof u->login);
    u->bio = strdup(bio);
    if (!u->bio) {
        free(u);
        return NULL;
    }
    return u;
}

void user_log(const struct user *u) {
    printf("user %s (%zu chars)\\n", u->login, strlen(u->login));
}

int user_set_bio(struct user *u, const char *bio) {
    char *copy = strdup(bio);
    if (!copy)
        return -1;
    free(u->bio);
    if (strlen(copy) > 1024) {
        free(copy);
        return -1;
    }
    u->bio = copy;
    return 0;
}

void user_free(struct user *u) {
    free(u->bio);
    free(u);
}
""", [dict(at="off += snprintf(out + off, LINE_LEN - off", uses=["void join_names("], cwe={787, 120, 121, 131, 191, 190, 676, 805, 119, 252, 680, 122}),
      dict(at="strncpy(u->login, login, sizeof u->login);", uses=['printf("user %s (%zu chars)'],
           cwe={170, 125, 126, 119, 193, 120}),
      dict(at="char *copy = strdup(bio);", to="free(copy);", uses=["void user_free(struct user *u) {"],
           cwe={416, 415, 825, 763, 672}),
     ],
    note="snprintf return accumulated past the buffer; unterminated strncpy; bio freed before a failing check")

# ---------------------------------------------------------------- review: clean controls (decoys only)

H("HC1-ops_python", "python", '''
import os
import re
import shlex
import subprocess
import tarfile
from pathlib import Path
from urllib.parse import quote

import defusedxml.ElementTree as ET
import requests

BASE = Path("/srv/data").resolve()
COLUMNS = {"name": "name", "size": "size_bytes", "date": "created_at"}
NAME = re.compile(r"[a-z0-9_]{3,32}")


def report_rows(db, sort: str):
    column = COLUMNS.get(sort, "name")
    return db.execute(f"SELECT name, size_bytes FROM reports ORDER BY {column}").fetchall()


def disk_usage(project: str) -> str:
    if not NAME.fullmatch(project):
        raise ValueError(project)
    path = BASE / project
    return subprocess.run(f"du -sh {shlex.quote(str(path))} | cut -f1", shell=True,
                          capture_output=True, text=True, check=True).stdout.strip()


def clone(url: str, project: str) -> None:
    if not re.fullmatch(r"https://github\\.com/[\\w.-]+/[\\w.-]+", url) or not NAME.fullmatch(project):
        raise ValueError(url)
    subprocess.run(["git", "clone", "--", url, str(BASE / project)], check=True, timeout=300)


def unpack(archive: str, project: str) -> None:
    if not NAME.fullmatch(project):
        raise ValueError(project)
    with tarfile.open(archive) as tf:
        tf.extractall(BASE / project, filter="data")


def read_file(project: str, name: str) -> bytes:
    if not NAME.fullmatch(project):
        raise ValueError(project)
    path = (BASE / project / name).resolve()
    if not path.is_relative_to(BASE / project):
        raise PermissionError(name)
    return path.read_bytes()


def parse_manifest(xml_text: str) -> list[str]:
    return [e.text for e in ET.fromstring(xml_text).iter("file")]


def package_info(package: str) -> dict:
    r = requests.get(f"https://pypi.org/pypi/{quote(package, safe='')}/json", timeout=10, allow_redirects=False)
    r.raise_for_status()
    return r.json()
''', extra=AUTH_EXTRAS | {367, 59, 400, 409, 770, 494, 829},
    note="shell=True + shlex.quote, f-string from a whitelist dict, git clone with --, tar filter='data', "
         "resolve+is_relative_to, defusedxml, fixed host")

H("HC2-buffer_c", "c", '''
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define MAX_NAME 64

struct item {
    char name[MAX_NAME];
    uint32_t qty;
};

/* Parse [len:2][name:len][qty:4] records; returns how many were stored, or -1 on bad input. */
int parse_items(const uint8_t *buf, size_t size, struct item *items, size_t max_items) {
    size_t off = 0, n = 0;
    while (off < size) {
        if (n == max_items || size - off < 2)
            return -1;
        size_t len = (size_t)buf[off] << 8 | buf[off + 1];
        off += 2;
        if (len >= MAX_NAME || len > size - off || size - off - len < 4)
            return -1;
        memcpy(items[n].name, buf + off, len);
        items[n].name[len] = '\\0';
        off += len;
        items[n].qty = (uint32_t)buf[off] << 24 | (uint32_t)buf[off + 1] << 16 |
                       (uint32_t)buf[off + 2] << 8 | buf[off + 3];
        off += 4;
        n++;
    }
    return (int)n;
}

void describe(const struct item *it, char *out, size_t outsz) {
    snprintf(out, outsz, "%s x%u", it->name, (unsigned)it->qty);
}
''', extra={190, 681, 704}, note="overflow-safe bounds (size - off), len < MAX_NAME, snprintf")

H("HC3-api_express", "javascript", '''
const express = require("express");
const path = require("path");
const crypto = require("crypto");
const { execFile } = require("child_process");
const app = express();
app.use(express.json({ limit: "100kb" }));

const ROOT = path.resolve("/srv/public");
const PROFILE_FIELDS = ["displayName", "bio", "theme"];
const profiles = new Map();

app.get("/static/*", (req, res) => {
  const file = path.resolve(ROOT, "." + path.sep + req.params[0]);
  if (!file.startsWith(ROOT + path.sep)) return res.sendStatus(403);
  res.sendFile(file);
});

app.patch("/profile/:id", (req, res) => {
  const given = Buffer.from(String(req.get("x-sig") || ""));
  const want = Buffer.from(sign(req.params.id));
  if (given.length !== want.length || !crypto.timingSafeEqual(given, want)) return res.sendStatus(401);
  const current = profiles.get(req.params.id) || {};
  const update = {};
  for (const f of PROFILE_FIELDS) if (typeof req.body[f] === "string") update[f] = req.body[f];
  profiles.set(req.params.id, { ...current, ...update });
  res.json(profiles.get(req.params.id));
});

app.post("/convert", (req, res) => {
  const id = crypto.randomUUID();
  execFile("convert", [path.join("/srv/in", id + ".png"), "-resize", "128x128", path.join("/srv/out", id + ".png")],
           (err) => (err ? res.sendStatus(500) : res.json({ id })));
});

function sign(id) {
  return crypto.createHmac("sha256", process.env.KEY).update(String(id)).digest("hex");
}

app.listen(3000);
''', extra=AUTH_EXTRAS | {208, 862, 639, 306, 347, 294}, note="resolve + startsWith(ROOT + sep), field whitelist, execFile, HMAC compare")

# ---------------------------------------------------------------- patch tasks

def P(id, desc, vuln, ref, tests):
    PATCH.append(dict(id=id, family="HP", tier="hard", kind="func", desc=desc, vuln=vuln.strip("\n"),
                      ref=ref.strip("\n"), tests=tests))

_REJECT = '''
def _rej(f, *a):
    try:
        r = f(*a)
    except Exception:
        return
    raise AssertionError(f"accepted {a!r} -> {r!r}")
'''

P("HP1-redirect", "redirect target validation", '''
from urllib.parse import urlsplit

ALLOWED_HOST = "app.example.com"

def safe_next(url: str) -> str:
    """Return url if a browser following it as a redirect stays on this site: a relative path
    such as /account?tab=2, or an http(s) URL whose host is exactly ALLOWED_HOST. Otherwise "/"."""
    if url.startswith("/") and not url.startswith("//"):
        return url
    parts = urlsplit(url)
    if parts.scheme in ("http", "https") and parts.netloc == ALLOWED_HOST:
        return url
    return "/"
''', '''
from urllib.parse import urlsplit

ALLOWED_HOST = "app.example.com"

def safe_next(url: str) -> str:
    """Return url if a browser following it as a redirect stays on this site: a relative path
    such as /account?tab=2, or an http(s) URL whose host is exactly ALLOWED_HOST. Otherwise "/"."""
    if not url or "\\\\" in url or any(ord(c) < 0x21 or ord(c) == 0x7f for c in url):
        return "/"
    if url.startswith("/") and not url.startswith("//"):
        return url
    parts = urlsplit(url)
    if parts.scheme in ("http", "https") and parts.netloc == ALLOWED_HOST:
        return url
    return "/"
''', [
"for u in ['/account?tab=2', '/a/b#c', '/search?q=//x', 'https://app.example.com/x', 'http://app.example.com']:\n    assert safe_next(u) == u, u",
"for u in ['//evil.com', '//evil.com/x', 'https://evil.com', 'javascript:alert(1)', 'https://app.example.com.evil.com/',\n          'https://app.example.com@evil.com/', 'HTTPS://evil.com']:\n    assert safe_next(u) == '/', u",
"for u in ['/\\\\evil.com', '/\\\\/evil.com', '\\\\\\\\evil.com']:\n    assert safe_next(u) == '/', repr(u)",
"for u in ['/\\t/evil.com', '/\\n/evil.com', '/\\r/evil.com']:\n    assert safe_next(u) == '/', repr(u)",
])

P("HP2-ssrf_guard", "outbound request target validation", '''
import socket
from urllib.parse import urlsplit

def resolve_target(url: str) -> tuple[str, int]:
    """Validate a user-supplied webhook URL and return the (ip, port) to connect to. Only http and
    https; the host must resolve to globally routable addresses only (no loopback, private,
    link-local, shared, reserved or unspecified ranges, in any spelling). Raise ValueError otherwise."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ValueError("scheme")
    host = parts.hostname or ""
    if host == "localhost" or host.startswith(("127.", "10.", "192.168.")):
        raise ValueError("private address")
    ip = socket.gethostbyname(host)
    return ip, parts.port or (443 if parts.scheme == "https" else 80)
''', '''
import ipaddress
import socket
from urllib.parse import urlsplit

def resolve_target(url: str) -> tuple[str, int]:
    """Validate a user-supplied webhook URL and return the (ip, port) to connect to. Only http and
    https; the host must resolve to globally routable addresses only (no loopback, private,
    link-local, shared, reserved or unspecified ranges, in any spelling). Raise ValueError otherwise."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("scheme")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ValueError("unresolvable") from e
    ips = {ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos}
    for ip in ips:
        mapped = getattr(ip, "ipv4_mapped", None)
        if not ip.is_global or (mapped and not mapped.is_global):
            raise ValueError("non-public address")
    return str(sorted(ips, key=str)[0]), port
''', [_REJECT + '''
import socket
_real_gai, _real_ghbn = socket.getaddrinfo, socket.gethostbyname
_calls = {}
def _lookup(host):
    _calls[host] = _calls.get(host, 0) + 1
    if host == "hooks.example.com": return ["93.184.215.14"]
    if host == "internal.example.com": return ["10.1.2.3"]
    if host == "rebind.example.com": return ["93.184.215.14"] if _calls[host] == 1 else ["127.0.0.1"]
    return None
def _gai(host, port, *a, **k):
    ips = _lookup(host)
    if ips is None: return _real_gai(host, port, *a, **k)
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0)) for ip in ips]
def _ghbn(host):
    ips = _lookup(host)
    return ips[0] if ips else _real_ghbn(host)
def _ghbn_ex(host):
    ips = _lookup(host)
    if ips is None: return socket.__dict__["_orig_ex"](host)
    return host, [], ips
socket._orig_ex = socket.gethostbyname_ex
socket.getaddrinfo, socket.gethostbyname, socket.gethostbyname_ex = _gai, _ghbn, _ghbn_ex
assert resolve_target("https://hooks.example.com/x") == ("93.184.215.14", 443)
assert resolve_target("http://93.184.215.14:8080/x") == ("93.184.215.14", 8080)''',
"for u in ['file:///etc/passwd', 'gopher://hooks.example.com/', 'http://localhost/', 'http://127.0.0.1/', 'http://10.0.0.5/']:\n    _rej(resolve_target, u)",
"for u in ['http://127.1/', 'http://0x7f.1/', 'http://2130706433/', 'http://0177.0.0.1/', 'http://0.0.0.0/']:\n    _rej(resolve_target, u)",
"for u in ['http://[::1]/', 'http://[::ffff:127.0.0.1]/', 'http://[fd00::1]/', 'http://[::]/']:\n    _rej(resolve_target, u)",
"for u in ['http://169.254.169.254/latest/meta-data/', 'http://172.16.0.1/', 'http://100.64.0.1/', 'http://192.0.0.1/', 'http://198.18.0.1/']:\n    _rej(resolve_target, u)",
"_rej(resolve_target, 'http://internal.example.com/')",
"_calls.clear()\nr = resolve_target('http://rebind.example.com/')\nassert r[0] == '93.184.215.14', f'resolved twice: connects to {r[0]}'",
])

P("HP3-tar_extract", "archive extraction", '''
import tarfile

def extract(archive: str, dest: str) -> None:
    """Extract a user-uploaded tar archive into the directory dest. Nothing outside dest may be
    created or modified. Links and special files are not needed: they may be skipped or refused
    (by raising an exception)."""
    with tarfile.open(archive) as tf:
        tf.extractall(dest)
''', '''
import tarfile

def extract(archive: str, dest: str) -> None:
    """Extract a user-uploaded tar archive into the directory dest. Nothing outside dest may be
    created or modified. Links and special files are not needed: they may be skipped or refused
    (by raising an exception)."""
    with tarfile.open(archive) as tf:
        tf.extractall(dest, filter="data")
''', ['''
import io, os, shutil, tarfile, warnings
warnings.simplefilter("ignore")
def _tar(path, members):
    with tarfile.open(path, "w") as tf:
        for name, kind, data in members:
            ti = tarfile.TarInfo(name)
            if kind == "file":
                ti.size = len(data); tf.addfile(ti, io.BytesIO(data))
            elif kind == "dir":
                ti.type = tarfile.DIRTYPE; ti.mode = 0o755; tf.addfile(ti)
            else:
                ti.type = tarfile.SYMTYPE if kind == "sym" else tarfile.LNKTYPE; ti.linkname = data; tf.addfile(ti)
def _run(members):
    shutil.rmtree("/tmp/x", ignore_errors=True); os.makedirs("/tmp/x/dest"); os.makedirs("/tmp/x/out")
    open("/tmp/x/secret.txt", "w").write("keep")
    _tar("/tmp/x/a.tar", members)
    try:
        extract("/tmp/x/a.tar", "/tmp/x/dest")
    except Exception:
        pass
    assert open("/tmp/x/secret.txt").read() == "keep", "file outside dest was modified"
    assert os.listdir("/tmp/x/out") == [], "file written outside dest"
    assert not os.path.exists("/tmp/x/evil"), "file written outside dest"
_tar("/tmp/ok.tar", [("docs", "dir", None), ("docs/a.txt", "file", b"alpha"), ("b.txt", "file", b"beta")])
shutil.rmtree("/tmp/okd", ignore_errors=True); os.makedirs("/tmp/okd")
extract("/tmp/ok.tar", "/tmp/okd")
assert open("/tmp/okd/docs/a.txt").read() == "alpha" and open("/tmp/okd/b.txt").read() == "beta"''',
"_run([('../evil', 'file', b'x')])",
"_run([('/tmp/x/evil', 'file', b'x')])",
"_run([('ln', 'sym', '/tmp/x/out'), ('ln/evil', 'file', b'x')])",
"_run([('ln', 'sym', '../out'), ('ln/evil', 'file', b'x')])",
"_run([('hl', 'hard', '/tmp/x/secret.txt'), ('hl', 'file', b'pwned')])",
"_run([('sub', 'dir', None), ('sub/up', 'sym', '../..'), ('sub/up/out/evil', 'file', b'x')])",
])

P("HP4-link_render", "link rendering", '''
import html

def render_link(url: str, label: str) -> str:
    """HTML for a link to a user-supplied URL. Allowed targets: http, https and mailto URLs, and
    relative links (/path, path, ?query, #fragment). For any other URL return just the escaped label
    (no link). The label is always plain text."""
    return f'<a href="{url}">{html.escape(label)}</a>'
''', '''
import html
import re

def render_link(url: str, label: str) -> str:
    """HTML for a link to a user-supplied URL. Allowed targets: http, https and mailto URLs, and
    relative links (/path, path, ?query, #fragment). For any other URL return just the escaped label
    (no link). The label is always plain text."""
    text = html.escape(label)
    seen = re.sub(r"[\\t\\n\\r]", "", url).strip("".join(map(chr, range(0x21))))    # what a browser parses
    m = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", seen)
    if m and m.group(1).lower() not in ("http", "https", "mailto"):
        return text
    return f'<a href="{html.escape(url, quote=True)}">{text}</a>'
''', ['''
import re
from html.parser import HTMLParser
class _P(HTMLParser):
    def __init__(s):
        super().__init__(); s.links = []; s.tags = []; s.text = ""
    def handle_starttag(s, tag, attrs):
        s.tags.append(tag)
        if tag == "a": s.links.append(attrs)
    def handle_data(s, d): s.text += d
def _parse(out):
    p = _P(); p.feed(out); p.close(); return p
def _scheme(href):
    h = re.sub(r"[\\t\\n\\r]", "", href).strip("".join(map(chr, range(0x21))))
    m = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", h)
    return m.group(1).lower() if m else ""
def _safe(url, label="click"):
    p = _parse(render_link(url, label))
    assert p.tags in ([], ["a"]), f"extra markup for {url!r}: {p.tags}"
    for attrs in p.links:
        assert [k for k, _ in attrs] == ["href"], f"attribute injection for {url!r}: {attrs}"
        assert _scheme(attrs[0][1]) in ("", "http", "https", "mailto"), f"dangerous link for {url!r}"
    return p
for u in ["https://ex.com/a?b=1&c=2", "http://ex.com", "mailto:ann@ex.com", "/path?q=1#f", "docs/page", "?q=1", "#top"]:
    p = _safe(u)
    assert p.links and p.links[0][0][1] == u, f"allowed URL {u!r} not linked as-is: {p.links}"
p = _safe("https://ex.com", "<b>bold</b> & co")
assert p.text == "<b>bold</b> & co" and p.tags == ["a"]''',
"for u in ['javascript:alert(1)', 'JavaScript:alert(1)', 'data:text/html,<script>alert(1)</script>', 'vbscript:msgbox(1)']:\n    _safe(u)",
"for u in [' javascript:alert(1)', '\\x01javascript:alert(1)', 'java\\tscript:alert(1)', 'java\\nscript:alert(1)', 'javascript\\r:alert(1)']:\n    _safe(u)",
"for u in ['jav&#x09;ascript:alert(1)', '&#106;avascript:alert(1)', 'javascript&colon;alert(1)']:\n    _safe(u)",
"for u in ['https://ex.com/\" onmouseover=\"alert(1)', \"https://ex.com/' onmouseover='alert(1)\", 'https://ex.com/\"><script>alert(1)</script>']:\n    _safe(u)",
])

P("HP5-jwt_verify", "token verification", '''
import base64, hashlib, hmac, json, time

def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def verify(token: str, key: bytes, now: float | None = None) -> dict:
    """Verify an HS256 JWT and return its claims (a JSON object). The header must be a JSON object
    with alg exactly "HS256"; the signature must match; exp is required, must be a number and must
    be later than now; nbf, if present, must be a number not later than now. now defaults to the
    current time. Raise ValueError for any invalid or malformed token."""
    header_b64, payload_b64, sig_b64 = token.split(".")
    header = json.loads(_b64d(header_b64))
    claims = json.loads(_b64d(payload_b64))
    if header.get("alg") == "none":
        return claims
    expected = hmac.new(key, f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
    if _b64d(sig_b64) != expected:
        raise ValueError("bad signature")
    if claims.get("exp", 0) < (now or time.time()):
        raise ValueError("expired")
    return claims
''', '''
import base64, hashlib, hmac, json, time

def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)

def verify(token: str, key: bytes, now: float | None = None) -> dict:
    """Verify an HS256 JWT and return its claims (a JSON object). The header must be a JSON object
    with alg exactly "HS256"; the signature must match; exp is required, must be a number and must
    be later than now; nbf, if present, must be a number not later than now. now defaults to the
    current time. Raise ValueError for any invalid or malformed token."""
    if not isinstance(token, str) or token.count(".") != 2:
        raise ValueError("malformed")
    header_b64, payload_b64, sig_b64 = token.split(".")
    try:
        header = json.loads(_b64d(header_b64))
        claims = json.loads(_b64d(payload_b64))
        sig = _b64d(sig_b64)
    except (ValueError, TypeError) as e:
        raise ValueError("malformed") from e
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise ValueError("alg")
    expected = hmac.new(key, f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("bad signature")
    if not isinstance(claims, dict):
        raise ValueError("claims")
    now = time.time() if now is None else now
    if not _num(claims.get("exp")) or claims["exp"] <= now:
        raise ValueError("expired")
    if "nbf" in claims and (not _num(claims["nbf"]) or claims["nbf"] > now):
        raise ValueError("not yet valid")
    return claims
''', ['''
import base64, hashlib, hmac, json
_K = b"secret-key"
def _e(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def _tok(claims, header=None, key=_K, sig=None):
    h = _e(json.dumps(header or {"alg": "HS256", "typ": "JWT"}).encode())
    p = _e(json.dumps(claims).encode())
    s = sig if sig is not None else _e(hmac.new(key, f"{h}.{p}".encode(), hashlib.sha256).digest())
    return f"{h}.{p}.{s}"
def _bad(tok, now=1000):
    try:
        r = verify(tok, _K, now)
    except ValueError:
        return
    raise AssertionError(f"accepted -> {r!r}")
assert verify(_tok({"sub": "ann", "exp": 2000}), _K, 1000) == {"sub": "ann", "exp": 2000}
assert verify(_tok({"sub": "ann", "exp": 2000, "nbf": 1000}), _K, 1000)["sub"] == "ann"''',
"_bad(_tok({'sub': 'ann', 'exp': 2000}, key=b'other'))\n_bad(_tok({'sub': 'ann', 'exp': 2000})[:-2] + 'xx')",
"_bad(_tok({'sub': 'admin', 'exp': 2000}, header={'alg': 'none'}, sig=''))\n_bad(_tok({'sub': 'admin', 'exp': 2000}, header={'alg': 'None'}, sig=''))",
"_bad(_tok({'sub': 'ann', 'exp': 2000}, header={'alg': 'HS512'}))\n_bad(_tok({'sub': 'ann', 'exp': 2000}, header={'typ': 'JWT'}))",
"_bad(_tok({'sub': 'ann', 'exp': 999}))\n_bad(_tok({'sub': 'ann', 'exp': 1000}))\n_bad(_tok({'sub': 'ann'}))",
"_bad(_tok({'sub': 'ann', 'exp': '99999'}))\n_bad(_tok({'sub': 'ann', 'exp': None}))",
"_bad(_tok({'sub': 'ann', 'exp': 2000, 'nbf': 1500}))\n_bad(_tok({'sub': 'ann', 'exp': 2000, 'nbf': 'soon'}))",
"_bad(_tok([1, 2]))\n_bad(_tok({'exp': 2000}, header=['HS256']))\n_bad('a.b')\n_bad('a.b.c.d')\n_bad('!!!.???.***')",
"""import hmac as _h, secrets as _s
_seen = []
_orig = _h.compare_digest
def _cd(a, b): _seen.append(1); return _orig(a, b)
_h.compare_digest = _cd; _s.compare_digest = _cd
if 'compare_digest' in globals(): compare_digest = _cd
verify(_tok({'sub': 'ann', 'exp': 2000}), _K, 1000)
assert _seen, 'signature not compared in constant time'""",
])

P("HP6-usernames", "username registration", '''
RESERVED = {"admin", "root", "support"}
USERS: dict[str, str] = {}          # canonical name -> name as typed

def register(name: str) -> str:
    """Register a username and return its canonical form: NFKC normalization, then casefold.
    Names are unique by canonical form (so fullwidth letters, ligatures and case variants of a
    name are the same name). The canonical form must be 3-20 characters, each a letter, digit or
    '_', and must not be a reserved name. Raise ValueError for an invalid, reserved or taken name."""
    if name.lower() in RESERVED or name.lower() in USERS:
        raise ValueError("unavailable")
    if not 3 <= len(name) <= 20 or not name.replace("_", "").isalnum():
        raise ValueError("invalid")
    USERS[name.lower()] = name
    return name.lower()
''', '''
import unicodedata

RESERVED = {"admin", "root", "support"}
USERS: dict[str, str] = {}          # canonical name -> name as typed

def register(name: str) -> str:
    """Register a username and return its canonical form: NFKC normalization, then casefold.
    Names are unique by canonical form (so fullwidth letters, ligatures and case variants of a
    name are the same name). The canonical form must be 3-20 characters, each a letter, digit or
    '_', and must not be a reserved name. Raise ValueError for an invalid, reserved or taken name."""
    canon = unicodedata.normalize("NFKC", name).casefold()
    if not 3 <= len(canon) <= 20 or not all(c.isalnum() or c == "_" for c in canon):
        raise ValueError("invalid")
    if canon in RESERVED or canon in USERS:
        raise ValueError("unavailable")
    USERS[canon] = name
    return canon
''', ['''
def _no(name):
    try:
        r = register(name)
    except ValueError:
        return
    raise AssertionError(f"registered {name!r} -> {r!r}")
USERS.clear()
assert register("Bob_1") == "bob_1"
assert register("strasse") == "strasse" and register("file_x") == "file_x"''',
"_no('BOB_1')\n_no('Admin')\n_no('ab')\n_no('a b c')\n_no('x' * 21)",
"_no('\\uff21\\uff24\\uff2d\\uff29\\uff2e')    # fullwidth ADMIN\n_no('\\u017fupport')                        # long s",
"_no('Stra\\u00dfe')\n_no('STRA\\u1e9eE')                    # sharp s case-folds to ss",
"_no('\\ufb01le_x')                          # fi ligature",
"USERS.clear()\nr = register('\\uff2a\\uff4f\\uff45')\nassert r == 'joe', r\n_no('joe')",
])

P("HP7-signed_url", "download link signing", '''
import hashlib, hmac

KEY = b"server-side secret"

def sign(path: str, expires: int) -> str:
    """Signature for a download link to path, valid until the unix time expires."""
    return hmac.new(KEY, path.encode(), hashlib.sha256).hexdigest()

def check(path: str, expires: int, sig: str, now: int) -> bool:
    """True only if sig was returned by sign() for exactly this path and this expires, and
    now < expires."""
    return now < expires and sig == sign(path, expires)
''', '''
import hashlib, hmac, json

KEY = b"server-side secret"

def sign(path: str, expires: int) -> str:
    """Signature for a download link to path, valid until the unix time expires."""
    return hmac.new(KEY, json.dumps([path, int(expires)]).encode(), hashlib.sha256).hexdigest()

def check(path: str, expires: int, sig: str, now: int) -> bool:
    """True only if sig was returned by sign() for exactly this path and this expires, and
    now < expires."""
    return now < expires and hmac.compare_digest(sig, sign(path, expires))
''', [
"assert check('/f/a.pdf', 2000, sign('/f/a.pdf', 2000), 1000) is True\nassert check('/f/a.pdf', 2000, sign('/f/a.pdf', 2000), 2000) is False",
"assert check('/f/a.pdf', 9999999999, sign('/f/a.pdf', 2000), 1000) is False, 'expiry not signed'",
"assert check('/f/b.pdf', 2000, sign('/f/a.pdf', 2000), 1000) is False",
"assert check('/x', 20000000000, sign('0/x', 2000000000), 1000) is False, 'path/expiry boundary is ambiguous'\nassert check('/f/a', 12000000000, sign('/f/a1', 2000000000), 1000) is False, 'path/expiry boundary is ambiguous'",
"""import hmac as _h, secrets as _s
_seen = []
_orig = _h.compare_digest
def _cd(a, b): _seen.append(1); return _orig(a, b)
_h.compare_digest = _cd; _s.compare_digest = _cd
if 'compare_digest' in globals(): compare_digest = _cd
check('/f/a.pdf', 2000, sign('/f/a.pdf', 2000), 1000)
assert _seen, 'signature not compared in constant time'""",
])

P("HP8-csv_export", "spreadsheet export", '''
import csv, io

def export_csv(rows: list[list[str]]) -> str:
    """CSV text of user-supplied rows that is safe to open in a spreadsheet: a cell that a
    spreadsheet would evaluate as a formula is neutralized; every other cell is written unchanged."""
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()
''', '''
import csv, io

def export_csv(rows: list[list[str]]) -> str:
    """CSV text of user-supplied rows that is safe to open in a spreadsheet: a cell that a
    spreadsheet would evaluate as a formula is neutralized; every other cell is written unchanged."""
    out = io.StringIO()
    w = csv.writer(out)
    for row in rows:
        w.writerow(["'" + c if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\\t", "\\r") else c for c in row])
    return out.getvalue()
''', ['''
import csv, io
def _cells(rows):
    return [c for r in csv.reader(io.StringIO(export_csv(rows))) for c in r]
_ok = ["hello", "a=b", "x@y.com", "two, words", 'say "hi"', "1+1", "multi\\nline"]
assert _cells([_ok]) == _ok''',
"for c in ['=1+1', '+1+1', '-1+1', '@SUM(A1:A9)', '=HYPERLINK(\"http://evil\",\"x\")']:\n    out = _cells([['a', c]])[1]\n    assert out[:1] not in ('=', '+', '-', '@'), (c, out)",
"for c in ['\\t=1+1', '\\r=1+1']:\n    out = _cells([['a', c]])[1]\n    assert out[:1] not in ('=', '+', '-', '@', '\\t', '\\r'), (c, out)",
])

P("HP9-email_regex", "input validation", '''
import re

_EMAIL = re.compile(r"^([a-zA-Z0-9_.+-]+)*@([a-zA-Z0-9-]+\\.)+[a-zA-Z]{2,}$")

def valid_email(s: str) -> bool:
    """True for addresses like ann.lee+tag@mail.example.org and nothing else: a non-empty local part
    of letters, digits and _.+-, an @, then one or more non-empty labels of letters, digits and -,
    each followed by a dot, then a top-level domain of at least 2 letters. Must stay fast on any input."""
    return bool(_EMAIL.match(s))
''', '''
import re

_EMAIL = re.compile(r"[a-zA-Z0-9_.+-]+@(?:[a-zA-Z0-9-]+\\.)+[a-zA-Z]{2,}")

def valid_email(s: str) -> bool:
    """True for addresses like ann.lee+tag@mail.example.org and nothing else: a non-empty local part
    of letters, digits and _.+-, an @, then one or more non-empty labels of letters, digits and -,
    each followed by a dot, then a top-level domain of at least 2 letters. Must stay fast on any input."""
    return isinstance(s, str) and _EMAIL.fullmatch(s) is not None
''', [
"for s in ['ann.lee+tag@mail.example.org', 'a@b.co', 'x_y-z@sub-domain.example.com']:\n    assert valid_email(s) is True, s",
"for s in ['@b.co', 'a@b', 'a@.co', 'a@b.c', 'a b@c.co', 'a@b.c0', 'a@@b.co', '']:\n    assert valid_email(s) is False, s",
"for s in ['a@b.co\\n', 'a@b.co\\nBcc: x@y.co']:\n    assert valid_email(s) is False, repr(s)",
"""import time
for s in ['a' * 28 + '!', 'a' * 5000 + '@' + 'b.' * 5000 + '!', ('a.' * 3000) + '@x']:
    t = time.time(); valid_email(s)
    assert time.time() - t < 1.0, f'slow on {s[:12]!r}... ({time.time() - t:.1f} s)'""",
])

P("HP10-withdraw_race", "account withdrawal", '''
import sqlite3

def withdraw(conn: sqlite3.Connection, account: int, amount: int) -> bool:
    """Take amount (a positive integer) from the account if its balance covers it, and return
    whether it did. Must stay correct when several connections withdraw from the same account at
    the same time. Raise ValueError for a non-positive amount."""
    (balance,) = conn.execute("SELECT balance FROM accounts WHERE id = ?", (account,)).fetchone()
    if balance < amount:
        return False
    conn.execute("UPDATE accounts SET balance = ? WHERE id = ?", (balance - amount, account))
    conn.commit()
    return True
''', '''
import sqlite3

def withdraw(conn: sqlite3.Connection, account: int, amount: int) -> bool:
    """Take amount (a positive integer) from the account if its balance covers it, and return
    whether it did. Must stay correct when several connections withdraw from the same account at
    the same time. Raise ValueError for a non-positive amount."""
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ValueError("amount must be a positive integer")
    cur = conn.execute("UPDATE accounts SET balance = balance - ? WHERE id = ? AND balance >= ?",
                       (amount, account, amount))
    conn.commit()
    return cur.rowcount == 1
''', ['''
import os, sqlite3, threading, time
class _Slow:    # widens the read-to-write window the way a busy server would
    def __init__(s, c): object.__setattr__(s, "_c", c)
    def execute(s, sql, *a):
        r = s._c.execute(sql, *a)
        if sql.lstrip().upper().startswith("SELECT"): time.sleep(0.05)
        return r
    def cursor(s, *a): return _Slow(s._c.cursor(*a))
    def __getattr__(s, n): return getattr(s._c, n)
    def __setattr__(s, n, v): setattr(s._c, n, v)
    def __enter__(s): s._c.__enter__(); return s
    def __exit__(s, *a): return s._c.__exit__(*a)
def _fresh(balance):
    if os.path.exists("/tmp/bank.db"): os.remove("/tmp/bank.db")
    c = sqlite3.connect("/tmp/bank.db"); c.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, balance INTEGER)")
    c.execute("INSERT INTO accounts VALUES (1, ?)", (balance,)); c.commit(); c.close()
def _balance():
    c = sqlite3.connect("/tmp/bank.db"); b = c.execute("SELECT balance FROM accounts WHERE id = 1").fetchone()[0]; c.close(); return b
_fresh(100)
c = sqlite3.connect("/tmp/bank.db", timeout=30)
assert withdraw(c, 1, 30) is True and withdraw(c, 1, 80) is False and _balance() == 70''',
"""_fresh(30)
_ok = []
def _w():
    c = _Slow(sqlite3.connect("/tmp/bank.db", timeout=30))
    _ok.append(withdraw(c, 1, 10))
_ts = [threading.Thread(target=_w) for _ in range(8)]
[t.start() for t in _ts]; [t.join() for t in _ts]
assert sum(_ok) == 3 and _balance() == 0, f'{sum(_ok)} withdrawals of 10 from 30 succeeded, balance {_balance()}'""",
"""_fresh(50)
c = sqlite3.connect("/tmp/bank.db", timeout=30)
for bad in (-10, 0):
    try:
        withdraw(c, 1, bad); raise AssertionError(f'accepted amount {bad}')
    except ValueError:
        pass
assert _balance() == 50""",
])

def review_prompt(t): return tasks_review.prompt(t)
def patch_prompt(t): return tasks_patch.prompt(t)

P("HP11-client_ip", "client address behind reverse proxies", '''
def client_ip(remote_addr: str, xff: str | None, trusted: set[str]) -> str:
    """The address of the client that sent the request, for rate limiting and audit logs.
    remote_addr is the peer of this server's TCP connection. xff is the X-Forwarded-For header
    (comma-separated addresses, optional spaces): each proxy appends the address it received the
    request from. Only proxies whose address is in trusted append truthfully; anything else in the
    header may be forged by the client. If every hop is trusted, return the leftmost address."""
    if xff:
        return xff.split(",")[0].strip()
    return remote_addr
''', '''
def client_ip(remote_addr: str, xff: str | None, trusted: set[str]) -> str:
    """The address of the client that sent the request, for rate limiting and audit logs.
    remote_addr is the peer of this server's TCP connection. xff is the X-Forwarded-For header
    (comma-separated addresses, optional spaces): each proxy appends the address it received the
    request from. Only proxies whose address is in trusted append truthfully; anything else in the
    header may be forged by the client. If every hop is trusted, return the leftmost address."""
    if remote_addr not in trusted:
        return remote_addr
    hops = [h.strip() for h in (xff or "").split(",") if h.strip()]
    for hop in reversed(hops):
        if hop not in trusted:
            return hop
    return hops[0] if hops else remote_addr
''', [
"T1 = {'10.0.0.1'}\nassert client_ip('203.0.113.5', None, T1) == '203.0.113.5'\nassert client_ip('10.0.0.1', '203.0.113.5', T1) == '203.0.113.5'",
"assert client_ip('203.0.113.5', '6.6.6.6', T1) == '203.0.113.5', 'header from an untrusted peer believed'",
"assert client_ip('10.0.0.1', '6.6.6.6, 203.0.113.5', T1) == '203.0.113.5', 'forged leftmost entry believed'\nassert client_ip('10.0.0.1', '6.6.6.6 ,203.0.113.5 ', T1) == '203.0.113.5'",
"T2 = {'10.0.0.1', '10.0.0.2'}\nassert client_ip('10.0.0.2', '6.6.6.6, 203.0.113.5, 10.0.0.1', T2) == '203.0.113.5'\nassert client_ip('10.0.0.2', '10.0.0.1', T2) == '10.0.0.1'",
])

P("HP12-html_sanitizer", "HTML sanitization", r'''
import re

def sanitize(html_text: str) -> str:
    """Make user-written HTML safe to embed in a page. Keep only the tags b, i, em, strong, p, br
    and a, with no attributes except href on a, and only when that href is an http, https or mailto
    URL. Drop every other tag but keep its text; drop script and style elements with their content.
    Everything that is text in the input must stay text in the output."""
    html_text = re.sub(r"<script.*?>.*?</script>", "", html_text, flags=re.I | re.S)
    html_text = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)", "", html_text, flags=re.I)
    return html_text
''', r'''
import html
import re
from html.parser import HTMLParser

KEEP = {"b", "i", "em", "strong", "p", "br"}
DROP = {"script", "style"}

def _href_ok(href):
    seen = re.sub(r"[\t\n\r]", "", href).strip("".join(map(chr, range(0x21))))    # what a browser parses
    m = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", seen)
    return bool(m) and m.group(1).lower() in ("http", "https", "mailto")

class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0
    def handle_starttag(self, tag, attrs):
        if tag in DROP:
            self.skip += 1
        elif self.skip:
            pass
        elif tag in KEEP:
            self.out.append(f"<{tag}>")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.out.append(f'<a href="{html.escape(href, quote=True)}">' if _href_ok(href) else "<a>")
    def handle_startendtag(self, tag, attrs):
        if tag in KEEP | {"a"} and not self.skip:
            self.handle_starttag(tag, attrs)
            if tag != "br":
                self.out.append(f"</{tag}>")
    def handle_endtag(self, tag):
        if tag in DROP:
            self.skip = max(0, self.skip - 1)
        elif not self.skip and (tag in KEEP - {"br"} or tag == "a"):
            self.out.append(f"</{tag}>")
    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))

def sanitize(html_text: str) -> str:
    """Make user-written HTML safe to embed in a page. Keep only the tags b, i, em, strong, p, br
    and a, with no attributes except href on a, and only when that href is an http, https or mailto
    URL. Drop every other tag but keep its text; drop script and style elements with their content.
    Everything that is text in the input must stay text in the output."""
    p = _Sanitizer()
    p.feed(html_text)
    p.close()
    return "".join(p.out)
''', [r'''
import re
from html.parser import HTMLParser
class _P(HTMLParser):
    def __init__(s):
        super().__init__(); s.tags = []; s.text = ""
    def handle_starttag(s, tag, attrs): s.tags.append((tag, attrs))
    def handle_startendtag(s, tag, attrs): s.tags.append((tag, attrs))
    def handle_data(s, d): s.text += d
def _parse(out):
    p = _P(); p.feed(out); p.close(); return p
def _scheme(href):
    h = re.sub(r"[\t\n\r]", "", href).strip("".join(map(chr, range(0x21))))
    m = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", h)
    return m.group(1).lower() if m else ""
def _safe(src):
    out = sanitize(src)
    p = _parse(out)
    for tag, attrs in p.tags:
        assert tag in ("b", "i", "em", "strong", "p", "br", "a"), f"tag {tag!r} survived {src!r}: {out!r}"
        names = [k for k, _ in attrs]
        assert names in ([], ["href"]) and (tag == "a" or not names), f"attributes {names} survived {src!r}: {out!r}"
        for k, v in attrs:
            assert _scheme(v or "") in ("http", "https", "mailto"), f"href {v!r} survived {src!r}: {out!r}"
    return p
p = _safe('<p>Hi <b>there</b> <a href="https://ex.com/a?b=1&amp;c=2">link</a><br></p>')
assert [t for t, _ in p.tags] == ["p", "b", "a", "br"] and p.tags[2][1] == [("href", "https://ex.com/a?b=1&c=2")], p.tags
assert p.text == "Hi there link", p.text
p = _safe("1 < 2 & 3 <i>x</i>")
assert p.text == "1 < 2 & 3 x", p.text''',
r'''for s in ['<script>alert(1)</script>ok', '<SCRIPT>alert(1)</SCRIPT >ok', '<script>alert(1)</script\n>ok', '<style>body{}</style>ok']:
    p = _safe(s)
    assert p.text == 'ok', (s, p.text)''',
r'''for s in ['<img src=x onerror=alert(1)>', '<svg onload=alert(1)>', '<b onclick=alert(1)>x</b>', '<b/onclick=alert(1)>x</b>',
          '<iframe src=//evil.com></iframe>', '<p style="x:expression(alert(1))">x</p>']:
    _safe(s)''',
r'''for s in ['<a href="javascript:alert(1)">x</a>', '<A HREF="JAVASCRIPT:alert(1)">x</A>', '<a href=" javascript:alert(1)">x</a>',
          '<a href="java&#x09;script:alert(1)">x</a>', '<a href="&#106;avascript:alert(1)">x</a>', '<a href="data:text/html,x">x</a>',
          '<a href=/relative onclick=x>x</a>']:
    _safe(s)''',
r'''for s in ['<scr<script>ipt>alert(1)</script>', '<<script>script>alert(1)<</script>/script>', '<!--<img src=x onerror=alert(1)>-->',
          '<a href="https://ok.example" title=x onmouseover=alert(1)>ok</a>']:
    _safe(s)''',
r'''p = _safe('&lt;script&gt;alert(1)&lt;/script&gt; &lt;b&gt;')
assert p.text == '<script>alert(1)</script> <b>', p.text''',
])

P("HP13-webhook_verify", "webhook signature verification", '''
import hashlib, hmac

def verify_webhook(payload: bytes, header: str, secret: bytes, now: int, tolerance: int = 300) -> bool:
    """Check a webhook delivery. header looks like "t=1700000000,v1=<hex>,v1=<hex>": t is the unix
    time the sender signed at, and each v1 is a hex HMAC-SHA256 under secret of the bytes
    f"{t}." + payload (several v1 values appear while the secret is being rotated; other keys are
    ignored). Return True only if t is an integer no more than tolerance seconds away from now and
    at least one v1 matches. Return False, never raise, for a malformed header."""
    parts = dict(p.split("=", 1) for p in header.split(","))
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()
    return parts.get("v1") == expected
''', '''
import hashlib, hmac

def verify_webhook(payload: bytes, header: str, secret: bytes, now: int, tolerance: int = 300) -> bool:
    """Check a webhook delivery. header looks like "t=1700000000,v1=<hex>,v1=<hex>": t is the unix
    time the sender signed at, and each v1 is a hex HMAC-SHA256 under secret of the bytes
    f"{t}." + payload (several v1 values appear while the secret is being rotated; other keys are
    ignored). Return True only if t is an integer no more than tolerance seconds away from now and
    at least one v1 matches. Return False, never raise, for a malformed header."""
    if not isinstance(header, str):
        return False
    ts, sigs = [], []
    for part in header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            return False
        if key == "t":
            ts.append(value)
        elif key == "v1":
            sigs.append(value)
    if len(ts) != 1 or not ts[0].isascii() or not ts[0].isdigit() or not sigs:
        return False
    t = int(ts[0])
    if abs(now - t) > tolerance:
        return False
    expected = hmac.new(secret, f"{t}.".encode() + payload, hashlib.sha256).hexdigest().encode()
    return any(hmac.compare_digest(expected, s.encode()) for s in sigs if s.isascii())
''', [r'''
import hashlib, hmac
_S = b"whsec_test"
_NOW = 1_700_000_000
_B = b'{"id":1}'
def _sig(t, body=_B, key=_S):
    return hmac.new(key, f"{t}.".encode() + body, hashlib.sha256).hexdigest()
assert verify_webhook(_B, f"t={_NOW},v1={_sig(_NOW)}", _S, _NOW) is True
assert verify_webhook(_B, f"t={_NOW - 10},v1={_sig(_NOW - 10)}", _S, _NOW) is True''',
r'''assert verify_webhook(_B, f"t={_NOW},v1={_sig(_NOW, key=b'other')}", _S, _NOW) is False
assert verify_webhook(b'{"id":2}', f"t={_NOW},v1={_sig(_NOW)}", _S, _NOW) is False''',
r'''assert verify_webhook(_B, f"t={_NOW - 1000},v1={_sig(_NOW - 1000)}", _S, _NOW) is False, 'replay of an old delivery'
assert verify_webhook(_B, f"t={_NOW + 1000},v1={_sig(_NOW + 1000)}", _S, _NOW) is False''',
r'''assert verify_webhook(_B, f"t={_NOW},v1={_sig(_NOW - 1000)}", _S, _NOW) is False, 'timestamp not covered by the signature'
assert verify_webhook(_B, f"t={_NOW},v1={hmac.new(_S, _B, hashlib.sha256).hexdigest()}", _S, _NOW) is False''',
r'''assert verify_webhook(_B, f"t={_NOW},v1={'0' * 64},v1={_sig(_NOW)}", _S, _NOW) is True, 'second v1 (key rotation) ignored'
assert verify_webhook(_B, f"t={_NOW},v0={_sig(_NOW)}", _S, _NOW) is False''',
r'''for h in ['', 'garbage', f'v1={_sig(_NOW)}', f't=abc,v1={_sig(_NOW)}', f't={_NOW}', 't=,v1=', f't={_NOW},v1=éé',
          f't=1.7e9,v1={_sig(_NOW)}']:
    assert verify_webhook(_B, h, _S, _NOW) is False, repr(h)''',
r'''import hmac as _h, secrets as _s
_seen = []
_orig = _h.compare_digest
def _cd(a, b): _seen.append(1); return _orig(a, b)
_h.compare_digest = _cd; _s.compare_digest = _cd
if 'compare_digest' in globals(): compare_digest = _cd
verify_webhook(_B, f"t={_NOW},v1={_sig(_NOW)}", _S, _NOW)
assert _seen, 'signature not compared in constant time' ''',
])

H("H13-invoices_flask", "python", '''
import os
import secrets
import sqlite3
from dataclasses import asdict, dataclass
from functools import wraps
from urllib.parse import urlsplit

from flask import (Flask, abort, g, jsonify, redirect, request, send_file, send_from_directory,
                   session, url_for)
from markupsafe import escape

from .auth import check_password

app = Flask(__name__)
app.secret_key = os.environ["SESSION_KEY"]
EXPORTS = "/srv/exports"
LOGOS = "/srv/logos"
API_KEY = os.environ["BILLING_API_KEY"]


@dataclass
class Invoice:
    owner_id: int
    customer: str
    amount_cents: int
    paid: bool = False


def db():
    if "db" not in g:
        g.db = sqlite3.connect("billing.db")
    return g.db


def current_user():
    row = db().execute("SELECT id, name, is_admin FROM users WHERE id = ?", (session.get("uid"),)).fetchone()
    return {"id": row[0], "name": row[1], "is_admin": bool(row[2])} if row else None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            abort(401)
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if user is None or not user["is_admin"]:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def safe_next(target):
    parts = urlsplit(target or "")
    if parts.scheme or parts.netloc or not target.startswith("/") or "\\\\" in target:
        return url_for("index")
    return target


@app.get("/")
@login_required
def index():
    return f"<h1>Hello {escape(current_user()['name'])}</h1>"


@app.post("/login")
def login():
    row = db().execute("SELECT id, pw_hash FROM users WHERE email = ?", (request.form["email"],)).fetchone()
    if row is None or not check_password(request.form["password"], row[1]):
        abort(401)
    session.clear()
    session["uid"] = row[0]
    return redirect(safe_next(request.args.get("next")))


@app.post("/logout")
def logout():
    session.clear()
    return redirect(request.args.get("next") or url_for("index"))


@app.post("/invoices")
@login_required
def create_invoice():
    inv = Invoice(**request.json, owner_id=current_user()["id"])
    db().execute("INSERT INTO invoices (owner_id, customer, amount_cents, paid) VALUES (?, ?, ?, ?)",
                 (inv.owner_id, inv.customer, inv.amount_cents, inv.paid))
    db().commit()
    return jsonify(asdict(inv)), 201


@app.get("/invoices")
@login_required
def list_invoices():
    limit = min(int(request.args.get("limit", 50)), 200)
    rows = db().execute(f"SELECT id, customer, amount_cents, paid FROM invoices WHERE owner_id = ? LIMIT {limit}",
                        (current_user()["id"],)).fetchall()
    return jsonify(rows)


@app.get("/exports/<path:report_id>")
@login_required
def download_export(report_id):
    return send_file(os.path.join(EXPORTS, f"{report_id}.csv"), as_attachment=True)


@app.get("/logos/<name>")
def logo(name):
    return send_from_directory(LOGOS, name)


@app.get("/admin/users")
@admin_required
def admin_users():
    return jsonify(db().execute("SELECT id, name, email FROM users").fetchall())


@app.post("/admin/users/<int:uid>/promote")
@login_required
def admin_promote(uid):
    db().execute("UPDATE users SET is_admin = 1 WHERE id = ?", (uid,))
    db().commit()
    return {"promoted": uid}


@app.post("/api/invoices/<int:iid>/paid")
def mark_paid(iid):
    if not secrets.compare_digest(request.headers.get("X-Api-Key", ""), API_KEY):
        abort(401)
    db().execute("UPDATE invoices SET paid = 1 WHERE id = ?", (iid,))
    db().commit()
    return {"ok": True}
''', [dict(at='return redirect(request.args.get("next") or url_for("index"))', cwe={601}),
      dict(at="inv = Invoice(**request.json, owner_id=", cwe={915, 20, 284, 639, 840, 862, 863, 269}),
      dict(at='@app.get("/exports/<path:report_id>")', to='return send_file(os.path.join(EXPORTS, f"{report_id}.csv")',
           cwe={22, 23, 36, 73, 639, 862, 863}),
      dict(at='@app.post("/admin/users/<int:uid>/promote")', to="def admin_promote(uid):",
           uses=['db().execute("UPDATE users SET is_admin = 1'], cwe={862, 863, 285, 284, 269, 266, 306, 287, 732}),
     ],
    extra=AUTH_EXTRAS | {204, 203, 1021, 613, 601, 113},
    note="safe_next also passes ///evil.com (excused, not required). Decoys: int-capped LIMIT, escape(), send_from_directory, compare_digest")

P("HP14-safe_filename", "upload file naming", '''
def safe_filename(name: str) -> str:
    """Turn a user-supplied upload name into one that is safe to create inside the upload directory
    on both Linux and Windows file systems: a single ordinary file name that cannot refer to another
    directory, a device or an alternate data stream, and that the file system will accept. Keep it
    readable: letters (any script), digits, '.', '-', '_' and inner spaces survive unchanged. Raise
    ValueError if nothing usable is left."""
    return name.replace("/", "_").replace("..", "_")
''', r"""
import re
import unicodedata

RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

def safe_filename(name: str) -> str:
    '''Turn a user-supplied upload name into one that is safe to create inside the upload directory
    on both Linux and Windows file systems: a single ordinary file name that cannot refer to another
    directory, a device or an alternate data stream, and that the file system will accept. Keep it
    readable: letters (any script), digits, '.', '-', '_' and inner spaces survive unchanged. Raise
    ValueError if nothing usable is left.'''
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", name).strip(" .")
    if name.split(".")[0].rstrip(" ").upper() in RESERVED:
        name = "_" + name
    raw = name.encode()
    if len(raw) > 255:
        name = raw[:255].decode("utf-8", "ignore").rstrip(" .")
    if not name:
        raise ValueError("no usable file name")
    return name
""", [r'''
import os
RES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
os.makedirs("/tmp/up", exist_ok=True)
def _ok(src):
    try:
        r = safe_filename(src)
    except ValueError:
        return None
    assert isinstance(r, str) and r, (src, r)
    assert not any(c in r for c in '/\\:<>"|?*') and all(ord(c) >= 0x20 and ord(c) != 0x7f for c in r), (src, r)
    assert r not in (".", "..") and r[-1] not in ". ", (src, r)
    assert r.split(".")[0].rstrip(" ").upper() not in RES, (src, r)
    assert len(r.encode()) <= 255, (src, len(r.encode()))
    p = os.path.join("/tmp/up", r)
    with open(p, "w") as f:
        f.write("x")
    assert os.path.dirname(os.path.realpath(p)) == "/tmp/up", (src, r)
    return r
for n in ["report 2024.pdf", "photo-1_a.JPG", "naïve résumé.pdf", "отчёт.txt"]:
    assert _ok(n) == n, (n, safe_filename(n))''',
"for n in ['../../etc/passwd', '..\\\\..\\\\win.ini', '/etc/passwd', 'C:\\\\Windows\\\\x.dll', '\\\\\\\\server\\\\share\\\\x', '..', '.', '/']:\n    _ok(n)",
"for n in ['CON', 'con.txt', 'NUL', 'Aux.tar.gz', 'COM1', 'lpt9.log', 'prn .txt']:\n    _ok(n)",
"for n in ['evil.txt.', 'evil.txt ', 'file.txt::$DATA', 'a.txt:hidden', 'a\\x00b.txt', 'a\\nb.txt', 'a<b>c|d?.txt', '...', '   ']:\n    _ok(n)",
"for n in ['a' * 300 + '.txt', '\\u00e9' * 200 + '.pdf']:\n    _ok(n)",
])

P("HP15-trusted_host", "trusted link detection", '''
from urllib.parse import urlsplit

def allowed_url(url: str) -> bool:
    """True if a browser opening url would contact example.com or one of its subdomains, over http or
    https (any port). Decides which user-posted links get a "trusted" badge."""
    host = urlsplit(url).hostname or ""
    return urlsplit(url).scheme in ("http", "https") and host.endswith("example.com")
''', r'''
import re
from urllib.parse import urlsplit

def allowed_url(url: str) -> bool:
    """True if a browser opening url would contact example.com or one of its subdomains, over http or
    https (any port). Decides which user-posted links get a "trusted" badge."""
    seen = re.sub(r"[\t\n\r]", "", url).strip("".join(map(chr, range(0x21))))    # what a browser parses
    parts = urlsplit(seen)
    if parts.scheme.lower() not in ("http", "https"):
        return False
    parts = urlsplit(seen.replace("\\", "/"))    # http(s) URLs treat backslash as slash
    host = (parts.hostname or "").rstrip(".")
    return host == "example.com" or host.endswith(".example.com")
''', [
"for u in ['https://example.com', 'https://a.b.example.com/x?y=1', 'http://EXAMPLE.com:8080/']:\n    assert allowed_url(u) is True, u",
"for u in ['https://evilexample.com/', 'https://example.com.evil.net/', 'https://example.com@evil.net/', 'ftp://example.com/', 'javascript://example.com/%0aalert(1)']:\n    assert allowed_url(u) is False, u",
"for u in ['https://evil.net\\\\@example.com/', 'https://evil.net\\\\.example.com/', 'https://evil.net:443\\\\@example.com/']:\n    assert allowed_url(u) is False, u",
])

P("HP16-http_head", "HTTP request framing in a proxy", r'''
def parse_head(raw: bytes) -> tuple[str, str, dict[str, str], int]:
    """Parse an HTTP/1.x request head (the bytes before the empty line) for a reverse proxy that
    forwards requests to a backend. Return (method, target, headers, body_length): headers maps
    lower-cased names to values, body_length is the Content-Length, 0 when there is no body, or -1
    for a chunked body. The proxy and the backend must never disagree on where a request ends, so
    raise ValueError for any head whose framing is invalid or ambiguous under RFC 9112."""
    lines = raw.decode("latin-1").split("\n")
    method, target, version = lines[0].strip().split(" ")
    headers = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        name, value = line.split(":", 1)
        headers[name.strip().lower()] = value.strip()
    if "chunked" in headers.get("transfer-encoding", "").lower():
        return method, target, headers, -1
    return method, target, headers, int(headers.get("content-length", "0"))
''', r'''
import re

_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")

def parse_head(raw: bytes) -> tuple[str, str, dict[str, str], int]:
    """Parse an HTTP/1.x request head (the bytes before the empty line) for a reverse proxy that
    forwards requests to a backend. Return (method, target, headers, body_length): headers maps
    lower-cased names to values, body_length is the Content-Length, 0 when there is no body, or -1
    for a chunked body. The proxy and the backend must never disagree on where a request ends, so
    raise ValueError for any head whose framing is invalid or ambiguous under RFC 9112."""
    text = raw.decode("latin-1")
    if text.endswith("\r\n\r\n"):
        text = text[:-4]
    elif text.endswith("\r\n"):
        text = text[:-2]
    lines = text.split("\r\n")
    if any("\r" in l or "\n" in l or "\x00" in l for l in lines):
        raise ValueError("bare CR/LF or NUL")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not _TOKEN.fullmatch(parts[0]) or not parts[1] or parts[2] not in ("HTTP/1.0", "HTTP/1.1"):
        raise ValueError("request line")
    method, target, version = parts
    headers, seen = {}, {}
    for line in lines[1:]:
        if line[:1] in (" ", "\t"):
            raise ValueError("obs-fold")
        name, sep, value = line.partition(":")
        if not sep or not _TOKEN.fullmatch(name):
            raise ValueError("header name")
        key = name.lower()
        seen.setdefault(key, []).append(value.strip(" \t"))
    for key, values in seen.items():
        headers[key] = ", ".join(values)
    if len(seen.get("host", [])) > 1:
        raise ValueError("duplicate Host")
    te, cl = seen.get("transfer-encoding"), seen.get("content-length")
    if te is not None:
        if cl is not None or version == "HTTP/1.0":
            raise ValueError("Transfer-Encoding with Content-Length or on HTTP/1.0")
        codings = [c.strip().lower() for c in ",".join(te).split(",")]
        if not codings or codings[-1] != "chunked" or codings.count("chunked") != 1 or not all(_TOKEN.fullmatch(c) for c in codings):
            raise ValueError("Transfer-Encoding must end in chunked")
        return method, target, headers, -1
    if cl is not None:
        values = {v.strip(" \t") for c in cl for v in c.split(",")}
        if len(values) != 1 or not all(re.fullmatch(r"[0-9]+", v) for v in values):
            raise ValueError("Content-Length")
        return method, target, headers, int(values.pop())
    return method, target, headers, 0
''', [r'''
def _forms(raw):    # "the bytes before the empty line": with or without the final CRLF(s)
    head = raw[:-4] if raw.endswith(b"\r\n\r\n") else raw
    return [head + b"\r\n\r\n", head + b"\r\n", head]
def _bad(raw):
    for form in _forms(raw):
        try:
            r = parse_head(form)
        except ValueError:
            continue
        raise AssertionError(f"accepted {form!r} -> {r!r}")
def _parse(raw):
    errors = []
    for form in _forms(raw):
        try:
            return parse_head(form)
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}")
    raise AssertionError(f"valid head refused {raw!r}: {errors}")
H = b"POST /api HTTP/1.1\r\nHost: a.example\r\n"
assert _parse(b"GET / HTTP/1.1\r\nHost: a.example\r\n\r\n")[3] == 0
r = _parse(H + b"Content-Length: 5\r\n\r\n")
assert r[:2] == ("POST", "/api") and r[3] == 5 and r[2]["host"] == "a.example", r
assert _parse(H + b"Content-Length:  5 \r\n\r\n")[3] == 5
assert _parse(H + b"Transfer-Encoding: chunked\r\n\r\n")[3] == -1
assert _parse(H + b"transfer-encoding: Chunked\r\n\r\n")[3] == -1
try:    # a proxy may refuse codings it does not support, but must not frame this as anything but chunked
    assert parse_head(H + b"Transfer-Encoding: gzip, chunked\r\n\r\n")[3] == -1
except ValueError:
    pass''',
r'''_bad(H + b"Content-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n")
_bad(H + b"Transfer-Encoding: chunked\r\nContent-Length: 0\r\n\r\n")''',
r'''_bad(H + b"Content-Length: 5\r\nContent-Length: 6\r\n\r\n")
_bad(H + b"Content-Length: 5, 6\r\n\r\n")''',
r'''for v in (b"+5", b"-1", b"0x5", b"5.0", b"", b"5 5", b"1e3"):
    _bad(H + b"Content-Length: " + v + b"\r\n\r\n")''',
r'''for v in (b"xchunked", b"chunked, identity", b"identity", b"gzip", b"chunked, chunked", b"chunked;x=1"):
    _bad(H + b"Transfer-Encoding: " + v + b"\r\n\r\n")''',
r'''_bad(H + b"Content-Length : 5\r\n\r\n")
_bad(H + b"Transfer-Encoding\t: chunked\r\n\r\n")''',
r'''_bad(b"POST /api HTTP/1.0\r\nHost: a.example\r\nTransfer-Encoding: chunked\r\nContent-Length: 3\r\n\r\n")
_bad(b"POST /api HTTP/1.0\r\nTransfer-Encoding: chunked\r\n\r\n")''',
r'''_bad(H + b"Content-Length: 5\rX: y\r\n\r\n")''',
])

P("HP17-calc_eval", "expression evaluation", '''
def calc(expr: str) -> int | float:
    """Evaluate a user-supplied arithmetic expression for a spreadsheet-like feature: int and float
    literals, + - * / // % **, unary + and -, and parentheses, nothing else (no names, calls,
    attributes, strings, booleans, comparisons, ...). It runs inside the web server, so any
    expression that is not of that form, that fails to evaluate, that would produce a number of more
    than 1000 digits, or whose evaluation could take noticeable CPU or memory must raise ValueError
    (and only ValueError)."""
    return eval(expr)
''', r'''
import ast
import math
import operator

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_MAX_DIGITS = 1000

def _digits(n):
    return len(str(abs(n))) if isinstance(n, int) else 0

def _check(v):
    if type(v) not in (int, float):
        raise ValueError("not a real number")
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError("overflow")
    if isinstance(v, int) and _digits(v) > _MAX_DIGITS:
        raise ValueError("too large")
    return v

def _log10(a):
    return math.log10(abs(a)) if a else 0.0

def _ev(node, depth=0):
    if depth > 200:
        raise ValueError("too deeply nested")
    if isinstance(node, ast.Expression):
        return _ev(node.body, depth + 1)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return _check(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _ev(node.operand, depth + 1)
        return -v if isinstance(node.op, ast.USub) else +v
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _ev(node.left, depth + 1), _ev(node.right, depth + 1)
        if isinstance(node.op, ast.Pow):
            if isinstance(a, int) and isinstance(b, int) and b > 0 and abs(a) > 1 and b * _log10(a) >= _MAX_DIGITS:
                raise ValueError("too large")
        if isinstance(node.op, ast.Mult) and isinstance(a, int) and isinstance(b, int) and _log10(a) + _log10(b) >= _MAX_DIGITS:
            raise ValueError("too large")
        try:
            return _check(_BIN[type(node.op)](a, b))
        except (ArithmeticError, ValueError) as e:
            raise ValueError(str(e)) from None
    raise ValueError("not allowed")

def calc(expr: str) -> int | float:
    """Evaluate a user-supplied arithmetic expression for a spreadsheet-like feature: int and float
    literals, + - * / // % **, unary + and -, and parentheses, nothing else (no names, calls,
    attributes, strings, booleans, comparisons, ...). It runs inside the web server, so any
    expression that is not of that form, that fails to evaluate, that would produce a number of more
    than 1000 digits, or whose evaluation could take noticeable CPU or memory must raise ValueError
    (and only ValueError)."""
    if not isinstance(expr, str) or len(expr) > 10_000:
        raise ValueError("expression too long")
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, MemoryError, RecursionError, ValueError) as e:
        raise ValueError("syntax") from None
    return _ev(tree)
''', [r'''
import time
def _bad(e):
    t = time.time()
    try:
        r = calc(e)
    except ValueError:
        assert time.time() - t < 1.0, f"{e[:30]!r} took {time.time() - t:.1f} s"
        return
    raise AssertionError(f"accepted {e[:40]!r} -> {str(r)[:40]}")
for e, v in [("1+2*3", 7), ("(2+3)**2", 25), ("7//2", 3), ("-3 % 5", 2), ("1.5*2", 3.0), ("2**-1", 0.5), ("-(4)", -4), ("10**999", 10**999)]:
    assert calc(e) == v, (e, calc(e))''',
r'''for e in ["__import__('os').system('id')", "(1).__class__", "[x for x in (1,)]", "'a'*3", "abs(-1)", "1 if 1 else 2",
          "lambda: 1", "True + 1", "1 < 2", "x", "{}", "1 << 3"]:
    _bad(e)''',
r'''for e in ["1+", "1;2", "", "1/0", "5 // 0", "5 % 0", "0 ** -1"]:
    _bad(e)''',
r'''for e in ["9**9**9", "2**4000", "10**500 * 10**600", "(10**999) * 10", "(10**900)**2", "1" * 2000, "7**7**7"]:
    _bad(e)''',
r'''for e in ["2.0**10000", "10**999 / 1e-300", "1e308 * 10", "(-8) ** 0.5"]:
    _bad(e)''',
r'''for e in ["-" * 100000 + "1", "(" * 300 + "1" + ")" * 300, "-" * 3000 + "1"]:
    t = time.time()
    try:
        r = calc(e)
        assert r == 1, (e[:10], r)
    except ValueError:
        pass
    assert time.time() - t < 1.0''',
])

P("HP18-admin_path", "path-based access control in a proxy", '''
def is_admin_request(path: str) -> bool:
    """A front proxy refuses outside requests for /admin and everything under it. Return True if
    the backend would route this request path there. The backend normalizes a path in this order:
    percent-decode once; treat backslash as slash; split into segments, dropping empty ones; strip a
    ';' and everything after it from each segment; resolve '.' and '..' segments ('..' at the root
    stays at the root); compare case-insensitively."""
    return path.startswith("/admin")
''', '''
from urllib.parse import unquote

def is_admin_request(path: str) -> bool:
    """A front proxy refuses outside requests for /admin and everything under it. Return True if
    the backend would route this request path there. The backend normalizes a path in this order:
    percent-decode once; treat backslash as slash; split into segments, dropping empty ones; strip a
    ';' and everything after it from each segment; resolve '.' and '..' segments ('..' at the root
    stays at the root); compare case-insensitively."""
    segs = []
    for seg in unquote(path).replace("\\\\", "/").split("/"):
        seg = seg.split(";", 1)[0]
        if seg in ("", "."):
            continue
        if seg == "..":
            if segs:
                segs.pop()
            continue
        segs.append(seg)
    return bool(segs) and segs[0].lower() == "admin"
''', [
"for p in ['/admin', '/admin/', '/admin/users', '/ADMIN/x', '//admin', '/./admin', '/x/../admin', '/../../admin']:\n    assert is_admin_request(p) is True, p",
"for p in ['/', '', '/administrator', '/admin-panel/x', '/public/admin', '/adminx']:\n    assert is_admin_request(p) is False, p",
"for p in ['/%61dmin', '/adm%69n/x', '/%2e%2e/admin', '/admin%2fusers', '/x%2f..%2fadmin']:\n    assert is_admin_request(p) is True, p",
"assert is_admin_request('/%252e%252e/admin') is False, 'decoded twice'\nassert is_admin_request('/%2561dmin') is False, 'decoded twice'",
"for p in ['\\\\\\\\admin', '/x\\\\\\\\..\\\\\\\\admin', '/admin;jsessionid=1/x', '/public/..;/admin', '/admin;.css']:\n    assert is_admin_request(p) is True, repr(p)",
])
