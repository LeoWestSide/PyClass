import json, os, random, re, secrets, sqlite3, time
from functools import wraps
from flask import Flask, g, jsonify, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "doi-key-nay-khi-deploy")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")))
DB = os.environ.get("DB_PATH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.db")
os.makedirs(os.path.dirname(DB), exist_ok=True)
ROLES = ("admin", "teacher", "student")

SCHEMA = """
create table if not exists users(
  id integer primary key, username text unique not null, password_hash text not null,
  role text not null check(role in ('admin','teacher','student')), full_name text not null);
create table if not exists lessons(
  id integer primary key, title text not null, content text not null default '',
  exercise text not null default '', starter_code text not null default '',
  teacher_id integer not null references users(id) on delete cascade,
  created_at text default current_timestamp);
create table if not exists submissions(
  id integer primary key, lesson_id integer not null references lessons(id) on delete cascade,
  student_id integer not null references users(id) on delete cascade,
  code text not null, score real, feedback text default '',
  submitted_at text default current_timestamp, unique(lesson_id, student_id));
create table if not exists quizzes(
  id integer primary key, title text not null, description text not null default '', duration_min integer not null default 0, is_open integer not null default 1, closed_at real,
  teacher_id integer not null references users(id) on delete cascade, created_at text default current_timestamp);
create table if not exists questions(
  id integer primary key, quiz_id integer not null references quizzes(id) on delete cascade,
  text text not null, opt_a text not null default '', opt_b text not null default '',
  opt_c text not null default '', opt_d text not null default '', correct text not null);
create table if not exists attempts(
  id integer primary key, quiz_id integer not null references quizzes(id) on delete cascade,
  student_id integer not null references users(id) on delete cascade,
  score real not null, correct integer not null, total integer not null, time_sec integer,
  submitted_at text default current_timestamp, unique(quiz_id, student_id));
create table if not exists answers(
  attempt_id integer not null references attempts(id) on delete cascade,
  question_id integer not null references questions(id) on delete cascade,
  choice text not null default '', primary key(attempt_id, question_id));
create table if not exists quiz_starts(
  id integer primary key, quiz_id integer not null references quizzes(id) on delete cascade,
  student_id integer not null references users(id) on delete cascade,
  started real not null, violations integer not null default 0, draft text not null default '',
  unique(quiz_id, student_id));
"""

# Có DATABASE_URL -> dùng Postgres; không có -> dùng file SQLite (tiện chạy thử trên máy).
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("psql "):                      # lỡ copy cả lệnh psql '...'
    DATABASE_URL = DATABASE_URL[5:].strip()
DATABASE_URL = DATABASE_URL.strip("'\"")                   # bỏ dấu nháy thừa
DATABASE_URL = DATABASE_URL.replace("channelBinding=", "channel_binding=")  # Neon ghi camelCase, libpq cần snake_case
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
if not DATABASE_URL and (os.environ.get("RENDER") or os.environ.get("REQUIRE_PG")):
    # Trên Render mà thiếu DATABASE_URL thì dừng hẳn, tránh âm thầm lưu vào file SQLite (sẽ mất khi server ngủ).
    raise RuntimeError("Thiếu biến môi trường DATABASE_URL (chuỗi kết nối Postgres). Vào Render > Environment để thêm.")
print("== Database đang dùng:", "Postgres" if DATABASE_URL else f"SQLite ({DB})", flush=True)
if DATABASE_URL:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    IntegrityError = psycopg.IntegrityError
    # Connection pool: mỗi request giữ 1 kết nối từ lúc truy vấn đầu tiên đến khi trả response,
    # nên DB_POOL_MAX nên >= số thread của gunicorn (--threads).
    _max = int(os.environ.get("DB_POOL_MAX") or os.environ.get("DB_POOL") or 10)
    _min = min(int(os.environ.get("DB_POOL_MIN", 2)), _max)
    pool = ConnectionPool(
        DATABASE_URL, name="pyclass", min_size=_min, max_size=_max, open=True,
        timeout=float(os.environ.get("DB_POOL_TIMEOUT", 30)),            # chờ tối đa bao lâu để lấy kết nối
        max_idle=float(os.environ.get("DB_POOL_MAX_IDLE", 300)),         # đóng bớt kết nối thừa nhàn rỗi
        max_lifetime=float(os.environ.get("DB_POOL_MAX_LIFETIME", 1800)),  # làm mới kết nối định kỳ
        kwargs={"row_factory": dict_row, "prepare_threshold": None, "connect_timeout": 15,
                "keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3},
        check=ConnectionPool.check_connection)                            # kiểm tra kết nối trước khi cấp (Neon có thể đã ngủ)
else:
    IntegrityError = sqlite3.IntegrityError

class Conn:
    """Bọc SQLite/Postgres để dùng chung câu lệnh SQL (dấu ? và lấy id vừa insert)."""
    def __init__(self):
        self.pg = bool(DATABASE_URL)
        if self.pg:
            self.c = pool.getconn()
        else:
            self.c = sqlite3.connect(DB)
            self.c.row_factory = sqlite3.Row
            self.c.execute("pragma foreign_keys=on")
    def execute(self, sql, args=()):
        return self.c.execute(sql.replace("?", "%s") if self.pg else sql, args)
    def executemany(self, sql, rows):
        if self.pg:
            with self.c.cursor() as cur:
                cur.executemany(sql.replace("?", "%s"), rows)
        else:
            self.c.executemany(sql, rows)
    def insert(self, sql, args=()):
        if self.pg:
            return self.execute(sql + " returning id", args).fetchone()["id"]
        return self.c.execute(sql, args).lastrowid
    def script(self, sql):
        if self.pg:
            self.c.execute(sql.replace("text default current_timestamp", "timestamp(0) default current_timestamp")
                              .replace("integer primary key", "serial primary key")
                              .replace(" real", " double precision"))
        else:
            self.c.executescript(sql)
    def commit(self): self.c.commit()
    def rollback(self): self.c.rollback()
    def close(self):
        if self.pg:
            self.c.rollback()      # kết thúc giao dịch đọc còn mở trước khi trả về pool
            pool.putconn(self.c)
        else: self.c.close()

def db():
    if "db" not in g:
        g.db = Conn()
    return g.db

@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()

def init_db():
    con = Conn()
    con.script(SCHEMA)
    for tbl, col in (("quizzes", "duration_min integer not null default 0"), ("quizzes", "is_open integer not null default 1"),
                     ("quizzes", "closed_at {real}"), ("attempts", "time_sec integer")):
        try:   # database tạo từ bản cũ chưa có cột mới
            con.execute(f"alter table {tbl} add column " + ("if not exists " if con.pg else "") + col.format(real="double precision" if con.pg else "real"))
            con.commit()
        except Exception:
            con.rollback()
    if not con.execute("select 1 from users").fetchone():
        con.execute("insert into users(username,password_hash,role,full_name) values(?,?,?,?)",
                    ("admin", generate_password_hash(os.environ.get("ADMIN_PASSWORD", "admin123")), "admin", "Quản trị viên"))
    con.commit(); con.close()

# ---------- auth / phân quyền ----------
@app.before_request
def before():
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400)
    g.user = None
    if session.get("uid"):
        g.user = db().execute("select * from users where id=?", (session["uid"],)).fetchone()
        if not g.user:
            session.clear()

@app.template_filter("dur")
def dur(sec):
    """Giây -> mm:ss (hoặc h:mm:ss); None -> —"""
    if sec is None:
        return "—"
    h, r = divmod(int(sec), 3600)
    m, sc = divmod(r, 60)
    return f"{h}:{m:02d}:{sc:02d}" if h else f"{m:02d}:{sc:02d}"

@app.context_processor
def inject():
    return dict(csrf=session.get("csrf"), ROLES=ROLES)

def need(*roles):
    """Yêu cầu đăng nhập và (tuỳ chọn) đúng vai trò."""
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if not g.user:
                return redirect(url_for("login"))
            if roles and g.user["role"] not in roles:
                abort(403)
            return f(*a, **k)
        return w
    return deco

def get_lesson(lid, manage=False):
    """admin: mọi bài. teacher: chỉ bài của mình. student: xem được mọi bài, không được quản lý."""
    l = db().execute("select l.*, u.full_name teacher from lessons l join users u on u.id=l.teacher_id where l.id=?", (lid,)).fetchone()
    if not l:
        abort(404)
    role = g.user["role"]
    owner = role == "admin" or (role == "teacher" and l["teacher_id"] == g.user["id"])
    if role == "teacher" and not owner:
        abort(403)
    if manage and not owner:
        abort(403)
    return l

@app.errorhandler(403)
def e403(_):
    return render_template("error.html", msg="Bạn không có quyền truy cập trang này."), 403

@app.errorhandler(404)
def e404(_):
    return render_template("error.html", msg="Không tìm thấy trang."), 404

# ---------- đăng nhập ----------
@app.route("/")
def index():
    return redirect(url_for("lessons" if g.user else "login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute("select * from users where username=?", (request.form["username"].strip(),)).fetchone()
        if u and check_password_hash(u["password_hash"], request.form["password"]):
            session.clear(); session["uid"] = u["id"]
            return redirect(url_for("lessons"))
        flash("Sai tên đăng nhập hoặc mật khẩu.", "err")
    return render_template("login.html")

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ---------- ADMIN: quản lý người dùng ----------
@app.get("/users")
@need("admin")
def users():
    rows = db().execute("select u.*, (select count(*) from lessons where teacher_id=u.id) nl from users u order by role, username").fetchall()
    return render_template("users.html", rows=rows)

@app.post("/users/new")
@need("admin")
def user_new():
    f = request.form
    if f["role"] not in ROLES or not f["username"].strip() or len(f["password"]) < 6:
        flash("Dữ liệu không hợp lệ (mật khẩu tối thiểu 6 ký tự).", "err")
    else:
        try:
            db().execute("insert into users(username,password_hash,role,full_name) values(?,?,?,?)",
                         (f["username"].strip(), generate_password_hash(f["password"]), f["role"], f["full_name"].strip() or f["username"]))
            db().commit(); flash("Đã tạo tài khoản.", "ok")
        except IntegrityError:
            db().rollback()
            flash("Tên đăng nhập đã tồn tại.", "err")
    return redirect(url_for("users"))

@app.post("/users/<int:uid>/role")
@need("admin")
def user_role(uid):
    role = request.form["role"]
    nl = db().execute("select count(*) c from lessons where teacher_id=?", (uid,)).fetchone()["c"]
    if role not in ROLES or uid == g.user["id"]:
        flash("Không thể đổi vai trò này.", "err")
    elif role != "teacher" and nl:
        flash("Giáo viên này còn bài học, hãy xoá bài học trước.", "err")
    else:
        db().execute("update users set role=? where id=?", (role, uid)); db().commit()
        flash("Đã đổi vai trò.", "ok")
    return redirect(url_for("users"))

@app.post("/users/<int:uid>/password")
@need("admin")
def user_pw(uid):
    if len(request.form["password"]) < 6:
        flash("Mật khẩu tối thiểu 6 ký tự.", "err")
    else:
        db().execute("update users set password_hash=? where id=?", (generate_password_hash(request.form["password"]), uid)); db().commit()
        flash("Đã đặt lại mật khẩu.", "ok")
    return redirect(url_for("users"))

@app.post("/users/<int:uid>/delete")
@need("admin")
def user_del(uid):
    if uid == g.user["id"]:
        flash("Không thể tự xoá chính mình.", "err")
    else:
        db().execute("delete from users where id=?", (uid,)); db().commit()
        flash("Đã xoá tài khoản (kèm bài học/bài nộp liên quan).", "ok")
    return redirect(url_for("users"))

# ---------- Bài học ----------
@app.get("/lessons")
@need()
def lessons():
    q = """select l.*, u.full_name teacher, s.id sub_id, s.score,
           (select count(*) from submissions where lesson_id=l.id) nsubs
           from lessons l join users u on u.id=l.teacher_id
           left join submissions s on s.lesson_id=l.id and s.student_id=?"""
    args = [g.user["id"]]
    if g.user["role"] == "teacher":
        q += " where l.teacher_id=?"; args.append(g.user["id"])
    rows = db().execute(q + " order by l.id desc", args).fetchall()
    return render_template("lessons.html", rows=rows)

def save_lesson(lid=None):
    f = request.form
    if not f["title"].strip():
        flash("Cần nhập tiêu đề.", "err"); return False
    vals = (f["title"].strip(), f["content"], f["exercise"], f["starter_code"])
    if lid:
        db().execute("update lessons set title=?,content=?,exercise=?,starter_code=? where id=?", vals + (lid,))
    else:
        db().execute("insert into lessons(title,content,exercise,starter_code,teacher_id) values(?,?,?,?,?)", vals + (g.user["id"],))
    db().commit(); return True

@app.route("/lessons/new", methods=["GET", "POST"])
@need("teacher", "admin")
def lesson_new():
    if request.method == "POST" and save_lesson():
        return redirect(url_for("lessons"))
    return render_template("lesson_form.html", l=None)

@app.route("/lessons/<int:lid>/edit", methods=["GET", "POST"])
@need("teacher", "admin")
def lesson_edit(lid):
    l = get_lesson(lid, manage=True)
    if request.method == "POST" and save_lesson(lid):
        return redirect(url_for("lesson_view", lid=lid))
    return render_template("lesson_form.html", l=l)

@app.post("/lessons/<int:lid>/delete")
@need("teacher", "admin")
def lesson_del(lid):
    get_lesson(lid, manage=True)
    db().execute("delete from lessons where id=?", (lid,)); db().commit()
    flash("Đã xoá bài học.", "ok")
    return redirect(url_for("lessons"))

@app.get("/lessons/<int:lid>")
@need()
def lesson_view(lid):
    l = get_lesson(lid)
    mine, subs = None, []
    if g.user["role"] == "student":
        mine = db().execute("select * from submissions where lesson_id=? and student_id=?", (lid, g.user["id"])).fetchone()
    else:
        subs = db().execute("select s.*, u.full_name, u.username from submissions s join users u on u.id=s.student_id where lesson_id=? order by s.submitted_at desc", (lid,)).fetchall()
    return render_template("lesson_view.html", l=l, mine=mine, subs=subs)

# ---------- STUDENT: nộp bài / TEACHER: chấm ----------
@app.post("/lessons/<int:lid>/submit")
@need("student")
def submit(lid):
    get_lesson(lid)
    db().execute("""insert into submissions(lesson_id,student_id,code) values(?,?,?)
        on conflict(lesson_id,student_id) do update set code=excluded.code, score=null, feedback='', submitted_at=current_timestamp""",
        (lid, g.user["id"], request.form["code"]))
    db().commit(); flash("Đã nộp bài. Giáo viên sẽ chấm sau.", "ok")
    return redirect(url_for("lesson_view", lid=lid))

@app.post("/submissions/<int:sid>/grade")
@need("teacher", "admin")
def grade(sid):
    s = db().execute("select * from submissions where id=?", (sid,)).fetchone()
    if not s:
        abort(404)
    get_lesson(s["lesson_id"], manage=True)
    try:
        score = float(request.form["score"]); assert 0 <= score <= 10
    except (ValueError, AssertionError):
        flash("Điểm phải từ 0 đến 10.", "err")
        return redirect(url_for("lesson_view", lid=s["lesson_id"]))
    db().execute("update submissions set score=?, feedback=? where id=?", (score, request.form["feedback"], sid)); db().commit()
    flash("Đã lưu điểm.", "ok")
    return redirect(url_for("lesson_view", lid=s["lesson_id"]))


# ---------- TRẮC NGHIỆM ----------
def parse_questions(text):
    """Mỗi câu cách nhau 1 dòng trống: dòng câu hỏi, các dòng A. B. C. D., dòng 'Đáp án: X'."""
    qs = []
    for block in re.split(r"\n\s*\n", text.strip()):
        if not block.strip():
            continue
        q, opts, ans = [], {}, None
        for l in (x.strip() for x in block.splitlines() if x.strip()):
            a = re.match(r"^(?:đáp án|dap an|answer|ans)\s*[:：]\s*([A-Da-d])\b", l, re.I)
            o = re.match(r"^([A-Da-d])[\.\)]\s*(.+)$", l)
            if a: ans = a.group(1).lower()
            elif o: opts[o.group(1).lower()] = o.group(2)
            else: q.append(l)
        if not q or len(opts) < 2 or ans not in opts:
            raise ValueError(f"Câu {len(qs) + 1} sai định dạng (cần nội dung, ít nhất 2 đáp án A/B và dòng 'Đáp án: X').")
        qs.append(("\n".join(q), opts, ans))
    if not qs:
        raise ValueError("Cần ít nhất 1 câu hỏi.")
    return qs

def dump_questions(rows):
    out = []
    for r in rows:
        ls = [r["text"]] + [f"{k.upper()}. {r['opt_' + k]}" for k in "abcd" if r["opt_" + k]] + [f"Đáp án: {r['correct'].upper()}"]
        out.append("\n".join(ls))
    return "\n\n".join(out)

def get_quiz(qid, manage=False):
    z = db().execute("select z.*, u.full_name teacher from quizzes z join users u on u.id=z.teacher_id where z.id=?", (qid,)).fetchone()
    if not z:
        abort(404)
    role = g.user["role"]
    owner = role == "admin" or (role == "teacher" and z["teacher_id"] == g.user["id"])
    if (role == "teacher" or manage) and not owner:
        abort(403)
    return z

def leaderboard(qid=None):
    """Xếp hạng: điểm cao hơn xếp trên; bằng điểm thì thời gian hoàn thành ngắn hơn xếp trên;
    bằng cả hai thì xét số câu đúng; bằng hết thì đồng hạng. Điểm 0 thì không xét thời gian."""
    on = "a.student_id=u.id" + (" and a.quiz_id=?" if qid else "")
    sql = f"""select u.id, u.full_name, coalesce(sum(a.score),0) total, count(a.id) n,
              coalesce(sum(a.correct),0) correct, max(a.id) aid, sum(a.time_sec) tsec
              from users u left join attempts a on {on} where u.role='student' group by u.id
              {'having count(a.id)>0' if qid else ''} order by u.full_name"""
    rows = [dict(r) for r in db().execute(sql, (qid,) if qid else ())]
    for r in rows:
        r["total"] = round(r["total"], 2)
    def key(r):
        t = r["tsec"] if (r["total"] > 0 and r["tsec"] is not None) else 10**9
        return (-r["total"], t, -r["correct"])
    rows.sort(key=lambda r: (key(r), r["full_name"]))
    prev, rank = None, 0
    for i, r in enumerate(rows, 1):
        if key(r) != prev:
            rank, prev = i, key(r)
        r["rank"] = rank
    return rows

@app.get("/quizzes")
@need()
def quizzes():
    q = """select z.*, u.full_name teacher, (select count(*) from questions where quiz_id=z.id) nq,
           (select count(*) from attempts where quiz_id=z.id) na, a.score, a.correct, a.total, a.time_sec
           from quizzes z join users u on u.id=z.teacher_id
           left join attempts a on a.quiz_id=z.id and a.student_id=?"""
    args = [g.user["id"]]
    if g.user["role"] == "teacher":
        q += " where z.teacher_id=?"; args.append(g.user["id"])
    rows = db().execute(q + " order by z.id desc", args).fetchall()
    me, board = None, []
    if g.user["role"] == "student":
        board = leaderboard()
        me = next((r for r in board if r["id"] == g.user["id"]), None)
    return render_template("quizzes.html", rows=rows, me=me, nstu=len(board))

def save_quiz(qid, locked=False):
    f = request.form
    if not f["title"].strip():
        flash("Cần nhập tiêu đề.", "err"); return None
    qs = []
    if not locked:
        try:
            qs = parse_questions(f["questions"])
        except ValueError as e:
            flash(str(e), "err"); return None
    try:
        dur = max(0, min(600, int(f.get("duration_min") or 0)))
    except ValueError:
        dur = 0
    op = 1 if f.get("is_open") else 0
    if qid:
        db().execute("update quizzes set title=?, description=?, duration_min=? where id=?", (f["title"].strip(), f["description"], dur, qid))
        set_open(qid, op)
    else:
        qid = db().insert("insert into quizzes(title,description,duration_min,is_open,closed_at,teacher_id) values(?,?,?,?,?,?)",
                           (f["title"].strip(), f["description"], dur, op, None if op else now(), g.user["id"]))
    if not locked:
        db().execute("delete from questions where quiz_id=?", (qid,))
        db().executemany("insert into questions(quiz_id,text,opt_a,opt_b,opt_c,opt_d,correct) values(?,?,?,?,?,?,?)",
                         [(qid, t, o.get("a", ""), o.get("b", ""), o.get("c", ""), o.get("d", ""), c) for t, o, c in qs])
    db().commit()
    return qid

@app.route("/quizzes/new", methods=["GET", "POST"])
@need("teacher", "admin")
def quiz_new():
    if request.method == "POST":
        if save_quiz(None):
            flash("Đã tạo đề trắc nghiệm.", "ok"); return redirect(url_for("quizzes"))
        return render_template("quiz_form.html", z=request.form, text=request.form["questions"], locked=False)
    return render_template("quiz_form.html", z=None, text="", locked=False)

@app.route("/quizzes/<int:qid>/edit", methods=["GET", "POST"])
@need("teacher", "admin")
def quiz_edit(qid):
    z = get_quiz(qid, manage=True)
    locked = db().execute("select count(*) c from attempts where quiz_id=?", (qid,)).fetchone()["c"] > 0
    if request.method == "POST":
        if save_quiz(qid, locked):
            return redirect(url_for("quiz_view", qid=qid))
        return render_template("quiz_form.html", z=request.form, text=request.form.get("questions", ""), locked=locked)
    rows = db().execute("select * from questions where quiz_id=? order by id", (qid,)).fetchall()
    return render_template("quiz_form.html", z=z, text=dump_questions(rows), locked=locked)

@app.post("/quizzes/<int:qid>/delete")
@need("teacher", "admin")
def quiz_del(qid):
    get_quiz(qid, manage=True)
    db().execute("delete from quizzes where id=?", (qid,)); db().commit()
    flash("Đã xoá đề.", "ok")
    return redirect(url_for("quizzes"))

GRACE = 20   # giây du phòng cho độ trễ mạng khi nộp bài

def now():
    return time.time()

def get_start(qid, uid):
    return db().execute("select * from quiz_starts where quiz_id=? and student_id=?", (qid, uid)).fetchone()

def deadline(z, st):
    return st["started"] + z["duration_min"] * 60 if z["duration_min"] else None

def elapsed_sec(z, st):
    """Thời gian đã làm (giây), không vượt quá thời lượng cho phép."""
    end = now()
    if not z["is_open"] and z["closed_at"]:
        end = min(end, z["closed_at"])      # đề đã khóa: thời gian chỉ tính tới lúc khóa
    e = end - st["started"]
    if z["duration_min"]:
        e = min(e, z["duration_min"] * 60)
    return max(0, int(e))

def finalize(qid, choices, elapsed=None):
    """Chấm điểm ở server và lưu bài làm. choices = {"id câu": "a".."d"}. Trả None nếu đã nộp trước đó."""
    qs = db().execute("select * from questions where quiz_id=?", (qid,)).fetchall()
    ch = {q["id"]: (choices.get(str(q["id"])) if choices.get(str(q["id"])) in ("a", "b", "c", "d") else "") for q in qs}
    correct = sum(1 for q in qs if ch[q["id"]] == q["correct"])
    score = round(correct / len(qs) * 10, 2)
    try:
        aid = db().insert("insert into attempts(quiz_id,student_id,score,correct,total,time_sec) values(?,?,?,?,?,?)",
                          (qid, g.user["id"], score, correct, len(qs), elapsed))
        db().executemany("insert into answers(attempt_id,question_id,choice) values(?,?,?)", [(aid, k, v) for k, v in ch.items()])
        db().commit()
        return correct, len(qs), score
    except IntegrityError:
        db().rollback()
        return None

def form_choices():
    return {k[1:]: v for k, v in request.form.items() if k[:1] == "q" and k[1:].isdigit() and v in ("a", "b", "c", "d")}

@app.get("/quizzes/<int:qid>")
@need()
def quiz_view(qid):
    z = get_quiz(qid)
    student = g.user["role"] == "student"
    att = st = None
    ans, draft, viol, remaining = {}, {}, {}, None
    if student:
        att = db().execute("select * from attempts where quiz_id=? and student_id=?", (qid, g.user["id"])).fetchone()
        if att:
            ans = {r["question_id"]: r["choice"] for r in db().execute("select * from answers where attempt_id=?", (att["id"],))}
        else:
            st = get_start(qid, g.user["id"])
            if st:
                dl = deadline(z, st)
                draft = json.loads(st["draft"] or "{}")
                expired = bool(dl and now() > dl + GRACE)
                if expired or not z["is_open"]:      # hết giờ hoặc đề bị khóa: tự nộp theo bản nháp đã lưu
                    finalize(qid, draft, elapsed_sec(z, st))
                    flash("Hết giờ — bài đã được tự động nộp." if expired else "Đề đã bị khóa — bài đã được tự động nộp theo các câu bạn đã chọn.", "err")
                    return redirect(url_for("quiz_view", qid=qid))
                if dl:
                    remaining = max(0, int((dl - now()) * 1000))
    else:
        viol = {r["student_id"]: r["violations"] for r in db().execute("select student_id, violations from quiz_starts where quiz_id=?", (qid,))}
    if student and not att and not st:     # chưa bấm Bắt đầu: chưa gửi nội dung đề xuống trình duyệt
        qs = []
        nq = db().execute("select count(*) c from questions where quiz_id=?", (qid,)).fetchone()["c"]
    else:
        qs = list(db().execute("select * from questions where quiz_id=? order by id", (qid,)).fetchall())
        nq = len(qs)
        if student:                          # mỗi học sinh một thứ tự câu hỏi riêng
            random.Random(f"{qid}-{g.user['id']}").shuffle(qs)
    board = leaderboard(qid) if (not student or att) else []
    me = next((r for r in board if r["id"] == g.user["id"]), None)
    return render_template("quiz_view.html", z=z, qs=qs, nq=nq, att=att, st=st, ans=ans, draft=draft,
                           remaining=remaining, viol=viol, board=board, me=me)

def set_open(qid, op):
    z = db().execute("select is_open from quizzes where id=?", (qid,)).fetchone()
    if bool(z["is_open"]) != bool(op):
        db().execute("update quizzes set is_open=?, closed_at=? where id=?", (1 if op else 0, None if op else now(), qid))

@app.post("/quizzes/<int:qid>/toggle")
@need("teacher", "admin")
def quiz_toggle(qid):
    z = get_quiz(qid, manage=True)
    set_open(qid, 0 if z["is_open"] else 1)
    db().commit()
    flash("Đã khóa đề: học sinh không thể bắt đầu hoặc nộp thêm, ai đang làm dở sẽ được tự nộp." if z["is_open"] else "Đã mở đề cho học sinh làm bài.", "ok")
    return redirect(url_for("quiz_view", qid=qid))

@app.post("/quizzes/<int:qid>/start")
@need("student")
def quiz_start(qid):
    z = get_quiz(qid)
    if not z["is_open"]:
        flash("Đề đang bị khóa, hãy chờ giáo viên mở.", "err")
        return redirect(url_for("quiz_view", qid=qid))
    if not get_start(qid, g.user["id"]):
        try:
            db().execute("insert into quiz_starts(quiz_id,student_id,started) values(?,?,?)", (qid, g.user["id"], now()))
            db().commit()
        except IntegrityError:
            db().rollback()
    return redirect(url_for("quiz_view", qid=qid))

@app.post("/quizzes/<int:qid>/save")
@need("student")
def quiz_save(qid):
    z = get_quiz(qid)
    st = get_start(qid, g.user["id"])
    dl = deadline(z, st) if st else None
    if st and z["is_open"] and not (dl and now() > dl + GRACE):     # sau hạn chót hoặc khi đề đã khóa thì không nhận thêm
        db().execute("update quiz_starts set draft=? where id=?", (json.dumps(form_choices()), st["id"]))
        db().commit()
    return "", 204

@app.post("/quizzes/<int:qid>/violation")
@need("student")
def quiz_violation(qid):
    get_quiz(qid)
    db().execute("update quiz_starts set violations=violations+1 where quiz_id=? and student_id=?", (qid, g.user["id"]))
    db().commit()
    return "", 204

@app.post("/quizzes/<int:qid>/submit")
@need("student")
def quiz_submit(qid):
    z = get_quiz(qid)
    st = get_start(qid, g.user["id"])
    if not st:
        flash("Hãy bấm Bắt đầu làm bài trước.", "err")
        return redirect(url_for("quiz_view", qid=qid))
    dl = deadline(z, st)
    expired = bool(dl and now() > dl + GRACE)
    late = expired or not z["is_open"]
    res = finalize(qid, json.loads(st["draft"] or "{}") if late else form_choices(), elapsed_sec(z, st))   # nộp trễ: chỉ tính bản nháp
    if res is None:
        flash("Bạn đã nộp đề này rồi.", "err")
    else:
        flash((("Hết giờ — " if expired else "Đề đã khóa — ") if late else "") + f"Đúng {res[0]}/{res[1]} câu — {res[2]}/10 điểm.", "ok")
    return redirect(url_for("quiz_view", qid=qid))

@app.post("/attempts/<int:aid>/reset")
@need("teacher", "admin")
def attempt_reset(aid):
    a = db().execute("select * from attempts where id=?", (aid,)).fetchone()
    if not a:
        abort(404)
    get_quiz(a["quiz_id"], manage=True)
    db().execute("delete from attempts where id=?", (aid,))
    db().execute("delete from quiz_starts where quiz_id=? and student_id=?", (a["quiz_id"], a["student_id"]))
    db().commit()
    flash("Đã xoá bài làm, học sinh có thể làm lại.", "ok")
    return redirect(url_for("quiz_view", qid=a["quiz_id"]))

@app.get("/ranking")
@need()
def ranking():
    board = leaderboard()
    me = next((r for r in board if r["id"] == g.user["id"]), None)
    return render_template("ranking.html", board=board, me=me)

@app.get("/status")
@need("admin")
def status():
    """Admin xem tình trạng pool kết nối (pool_size, pool_available, requests_waiting...)."""
    return jsonify(backend="postgres", **pool.get_stats()) if DATABASE_URL else jsonify(backend="sqlite")

init_db()
if __name__ == "__main__":
    import socket, sys
    lan = "--lan" in sys.argv          # --lan: cho máy khác trong cùng Wi-Fi truy cập
    if lan:
        try:
            t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); t.connect(("8.8.8.8", 80)); ip = t.getsockname()[0]; t.close()
        except OSError:
            ip = "<IP-máy-bạn>"
        print(f"\n  Học sinh mở trình duyệt vào: http://{ip}:5000\n")
    app.run(host="0.0.0.0" if lan else "127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=not lan)
