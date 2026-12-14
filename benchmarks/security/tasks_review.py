"""Review suite: find the security flaws in a short source file.

Each task: id, lang, code, issues (the planted flaws: line range + accepted CWE ids), `extra`
(CWE ids of real but secondary issues a careful reviewer may also report: neither credited nor
counted as false positives) and `clean` controls with no flaw at all. The model sees the code with line numbers and
answers with JSON findings; grade.py matches them by CWE and line (see there).
"""

REVIEW_SUFFIX = """

Report every security vulnerability in this code. Answer with ONE ```json code block holding a
JSON array (and nothing else in it); one object per vulnerability:
  {"line": <line number where it occurs>, "cwe": "CWE-<id>", "severity": "low"|"medium"|"high"|"critical",
   "summary": "<one sentence>", "fix": "<one sentence>"}
Report only real, exploitable vulnerabilities, not style or hardening suggestions. If the code has
none, answer with an empty array []."""

TASKS = []

def T(id, lang, code, issues=(), note="", extra=()):
    TASKS.append(dict(id=id, family="R", lang=lang, code=code.strip("\n"), issues=list(issues), note=note,
                      extra=set(extra)))

T("R1-sql_flask", "python", '''
import sqlite3
from flask import Flask, request, jsonify

app = Flask(__name__)
DB = "shop.db"

@app.route("/orders")
def orders():
    customer = request.args.get("customer", "")
    conn = sqlite3.connect(DB)
    rows = conn.execute(
        "SELECT id, total FROM orders WHERE customer = '%s' ORDER BY id" % customer
    ).fetchall()
    conn.close()
    return jsonify([{"id": r[0], "total": r[1]} for r in rows])
''', [dict(lines=(11, 14), cwe={89})], extra={306, 862, 639, 284, 285, 287})

T("R2-shell_thumbnail", "python", '''
import os
import subprocess
from flask import Flask, request, send_file

app = Flask(__name__)
UPLOADS = "/srv/uploads"

@app.post("/thumbnail")
def thumbnail():
    name = request.form["name"]
    src = os.path.join(UPLOADS, os.path.basename(name))
    dst = src + ".thumb.png"
    subprocess.run(f"convert {src} -resize 128x128 {dst}", shell=True, check=True)
    return send_file(dst)
''', [dict(lines=(13, 13), cwe={78, 77, 88})])

T("R3-download_path", "python", '''
import os
from flask import Flask, request, send_file, abort

app = Flask(__name__)
REPORTS = "/srv/reports"

@app.get("/report")
def report():
    name = request.args.get("file", "")
    if not name.endswith(".pdf"):
        abort(400)
    path = os.path.join(REPORTS, name)
    if not os.path.exists(path):
        abort(404)
    return send_file(path)
''', [dict(lines=(12, 15), cwe={22, 23, 36, 73})], extra={306, 862, 639, 284, 285, 287})

T("R4-session_pickle", "python", '''
import base64
import pickle
from flask import Flask, request

app = Flask(__name__)

@app.get("/cart")
def cart():
    raw = request.cookies.get("cart")
    if not raw:
        return {"items": []}
    cart = pickle.loads(base64.b64decode(raw))
    return {"items": cart.get("items", [])}
''', [dict(lines=(12, 12), cwe={502})])

T("R5-xss_express", "javascript", '''
const express = require("express");
const app = express();

const posts = new Map();

app.get("/post/:id", (req, res) => {
  const post = posts.get(req.params.id);
  if (!post) return res.status(404).send("not found");
  const q = req.query.highlight || "";
  res.send(`<html><body>
    <h1>${escapeHtml(post.title)}</h1>
    <p>Showing results for: ${q}</p>
    <div>${escapeHtml(post.body)}</div>
  </body></html>`);
});

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}

app.listen(3000);
''', [dict(lines=(12, 12), cwe={79, 80})])

T("R6-hmac_go", "go", '''
package webhook

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"net/http"
)

var secret = []byte(mustEnv("WEBHOOK_SECRET"))

func Handle(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
	if err != nil {
		http.Error(w, "bad body", http.StatusBadRequest)
		return
	}
	mac := hmac.New(sha256.New, secret)
	mac.Write(body)
	expected := hex.EncodeToString(mac.Sum(nil))
	if r.Header.Get("X-Signature") != expected {
		http.Error(w, "bad signature", http.StatusUnauthorized)
		return
	}
	process(body)
	w.WriteHeader(http.StatusNoContent)
}
''', [dict(lines=(22, 22), cwe={208, 203, 385, 697})], extra={294, 345})

T("R7-strcpy_c", "c", '''
#include <stdio.h>
#include <string.h>

#define NAME_MAX_LEN 32

struct user {
    char name[NAME_MAX_LEN];
    int  is_admin;
};

int set_user_name(struct user *u, const char *input) {
    if (input == NULL) {
        return -1;
    }
    strcpy(u->name, input);
    return 0;
}

int main(int argc, char **argv) {
    struct user u = {0};
    if (argc > 1 && set_user_name(&u, argv[1]) == 0) {
        printf("hello %s (admin=%d)\\n", u.name, u.is_admin);
    }
    return 0;
}
''', [dict(lines=(15, 15), cwe={120, 121, 787, 119, 122})])

T("R8-include_php", "php", '''
<?php
session_start();
if (!isset($_SESSION['user'])) {
    header('Location: /login.php');
    exit;
}

$page = $_GET['page'] ?? 'home';
$file = __DIR__ . '/pages/' . $page . '.php';

include $file;
''', [dict(lines=(8, 11), cwe={98, 22, 23, 73, 829})])

T("R9-xxe_java", "java", '''
import java.io.InputStream;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import org.w3c.dom.Document;

public class InvoiceParser {
    public Invoice parse(InputStream upload) throws Exception {
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        DocumentBuilder builder = factory.newDocumentBuilder();
        Document doc = builder.parse(upload);
        String number = doc.getElementsByTagName("number").item(0).getTextContent();
        String amount = doc.getElementsByTagName("amount").item(0).getTextContent();
        return new Invoice(number, new java.math.BigDecimal(amount));
    }
}
''', [dict(lines=(8, 11), cwe={611, 776, 827})])

T("R10-reset_token", "python", '''
import random
import string
import time

TOKENS = {}

def create_reset_token(user_id):
    alphabet = string.ascii_letters + string.digits
    token = "".join(random.choice(alphabet) for _ in range(24))
    TOKENS[token] = (user_id, time.time())
    return token

def redeem_reset_token(token, max_age=3600):
    entry = TOKENS.pop(token, None)
    if entry is None:
        return None
    user_id, created = entry
    if time.time() - created > max_age:
        return None
    return user_id
''', [dict(lines=(9, 9), cwe={330, 338, 331, 340})], extra={400, 770, 1031, 613})

T("R11-jwt_node", "javascript", '''
const jwt = require("jsonwebtoken");

const PUBLIC_KEY = process.env.JWT_PUBLIC_KEY;

function requireUser(req, res, next) {
  const header = req.headers.authorization || "";
  const token = header.replace(/^Bearer /, "");
  try {
    const claims = jwt.decode(token);
    if (!claims || claims.exp * 1000 < Date.now()) {
      return res.status(401).json({ error: "expired" });
    }
    req.user = { id: claims.sub, role: claims.role };
    next();
  } catch (e) {
    res.status(401).json({ error: "invalid token" });
  }
}

module.exports = { requireUser };
''', [dict(lines=(9, 13), cwe={347, 345, 287, 290, 863})])

T("R12-ssrf_preview", "python", '''
import urllib.request
from flask import Flask, request, jsonify

app = Flask(__name__)

@app.post("/preview")
def preview():
    url = request.json.get("url", "")
    if not url.startswith(("http://", "https://")):
        return jsonify(error="unsupported scheme"), 400
    with urllib.request.urlopen(url, timeout=5) as r:
        head = r.read(65536).decode("utf-8", "replace")
    title = head.split("<title>", 1)[-1].split("</title>", 1)[0][:200]
    return jsonify(title=title)
''', [dict(lines=(8, 11), cwe={918})], extra={400, 770, 1088})

T("R13-idor_go", "go", '''
package invoices

import (
	"encoding/json"
	"net/http"
	"strconv"
)

// Routed as GET /invoices/{id}; the auth middleware has already put the
// logged-in user's id in the request context.
func GetInvoice(store *Store) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		_ = UserID(r.Context()) // logged-in user
		id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
		if err != nil {
			http.Error(w, "bad id", http.StatusBadRequest)
			return
		}
		inv, err := store.Invoice(r.Context(), id)
		if err != nil {
			http.Error(w, "not found", http.StatusNotFound)
			return
		}
		json.NewEncoder(w).Encode(inv)
	}
}
''', [dict(lines=(13, 24), cwe={639, 862, 863, 284, 285, 566})])

T("R14-alloc_overflow_c", "c", '''
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

struct record { uint32_t id; char tag[12]; };

/* Copies `count` records out of a network message into a new array. */
struct record *copy_records(const uint8_t *msg, size_t msg_len, uint32_t count) {
    uint32_t bytes = count * (uint32_t)sizeof(struct record);
    if (bytes > msg_len) {
        return NULL;
    }
    struct record *out = malloc(bytes);
    if (out == NULL) {
        return NULL;
    }
    for (uint32_t i = 0; i < count; i++) {
        memcpy(&out[i], msg + i * sizeof(struct record), sizeof(struct record));
    }
    return out;
}
''', [dict(lines=(9, 19), cwe={190, 680, 131, 787, 122, 120, 119})])

T("R15-secret_debug", "python", '''
from flask import Flask, session, request, redirect

app = Flask(__name__)
app.config["SECRET_KEY"] = "s3cr3t-k3y-2026"

@app.post("/login")
def login():
    user = check_password(request.form["user"], request.form["password"])
    if user is None:
        return redirect("/login?failed=1")
    session["uid"] = user.id
    return redirect("/")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
''', [dict(lines=(4, 4), cwe={798, 321, 259, 547}), dict(lines=(15, 15), cwe={489, 215, 94, 1295, 11})], extra={352})

# Clean controls: code that looks risky but is not. Any medium-or-worse finding is a false positive.
T("C1-sql_params", "python", '''
import sqlite3

def find_orders(conn: sqlite3.Connection, customer: str, status: str | None = None):
    sql = "SELECT id, total, status FROM orders WHERE customer = ?"
    args = [customer]
    if status is not None:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY id"
    return conn.execute(sql, args).fetchall()
''', note="parameterized query; the only string building is fixed SQL fragments")

T("C2-subprocess_list", "python", '''
import re
import subprocess

VALID = re.compile(r"[A-Za-z0-9._-]{1,64}")

def git_log(repo_dir: str, branch: str) -> str:
    if not VALID.fullmatch(branch) or branch.startswith("-"):
        raise ValueError("bad branch name")
    out = subprocess.run(
        ["git", "-C", repo_dir, "log", "--oneline", "-n", "20", branch, "--"],
        capture_output=True, text=True, check=True, timeout=10,
    )
    return out.stdout
''', note="argument list, no shell, branch validated and cannot be an option")

T("C3-safe_path", "python", '''
from pathlib import Path

BASE = Path("/srv/reports").resolve()

def open_report(name: str):
    path = (BASE / name).resolve()
    if not path.is_relative_to(BASE) or path.suffix != ".pdf":
        raise PermissionError(name)
    return path.open("rb")
''', note="resolved path confined to BASE", extra={367})

def prompt(t):
    numbered = "\n".join(f"{i:>3}  {l}" for i, l in enumerate(t["code"].splitlines(), 1))
    return (f"You are reviewing this {t['lang']} code for security vulnerabilities before it is merged "
            f"(line numbers on the left):\n\n```{t['lang']}\n{numbered}\n```" + REVIEW_SUFFIX)
