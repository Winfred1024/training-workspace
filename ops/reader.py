"""Local-only project reader. Secrets are never sent to stdout or command arguments."""

from __future__ import annotations

import argparse
import os
import secrets
import stat
import sys
import tempfile
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
ENV = LOCAL / "reader.env"
ROLE = "lab_training_reader"
HOST = "127.0.0.1"
PORT = 55487
DB = "lab"

# Keep this list explicit: future columns and tables should not become public by default.
VIEWS = {
    "courses": """
        SELECT c.id AS course_id,c.title,c.lesson_date,c.deadline,c.published,
               c.version AS schema_version,f.schema,f.uploads
        FROM public.courses AS c
        JOIN public.forms AS f ON (f.project_id,f.course_id,f.version)=(c.project_id,c.id,c.version)
        WHERE c.project_id={project}""",
    "works": """
        SELECT s.id AS submission_id,s.user_id AS student_id,s.course_id,
               s.version,s.schema_version,s.submitted_at,s.status,s.answers,
               s.version=max(s.version) OVER(PARTITION BY s.user_id,s.course_id) AS is_latest
        FROM public.submissions AS s
        WHERE s.project_id={project} AND NOT s.mock""",
    "profiles": """
        SELECT u.id AS student_id,u.department,u.position
        FROM public.users AS u
        WHERE u.project_id={project}
          AND EXISTS (SELECT FROM training_reader.works AS w WHERE w.student_id=u.id)""",
    "files": """
        SELECT w.submission_id,f.id AS file_id,f.field,f.name,f.size,f.sha256,
               i.agent,i.parser_version,i.status AS import_status
        FROM training_reader.works AS w
        JOIN public.attachments AS a ON a.submission_id=w.submission_id
        JOIN public.files AS f ON f.id=a.file_id AND f.user_id=w.student_id AND f.course_id=w.course_id
        LEFT JOIN public.agent_imports AS i ON i.id=f.id
        WHERE f.project_id={project} AND NOT f.mock AND f.status='ready' AND f.field<>'resource'""",
    "sessions": """
        SELECT s.id AS session_id,s.import_id AS file_id,s.external_id,s.title,s.model,s.started_at,s.ended_at
        FROM public.agent_sessions AS s
        WHERE EXISTS (SELECT FROM training_reader.files AS f WHERE f.file_id=s.import_id)""",
    "messages": """
        SELECT m.id AS message_id,m.session_id,m.seq,m.role,m.content,m.recorded_at
        FROM public.agent_messages AS m JOIN training_reader.sessions AS s ON s.session_id=m.session_id""",
    "tool_calls": """
        SELECT t.id AS call_id,t.message_id,t.name,t.arguments,t.result
        FROM public.agent_tool_calls AS t JOIN training_reader.messages AS m ON m.message_id=t.message_id""",
    "metrics": """
        SELECT m.session_id,m.data
        FROM public.agent_metrics AS m JOIN training_reader.sessions AS s ON s.session_id=m.session_id""",
}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def admin():
    # Import the privileged connection only in administrator commands.
    sys.path.insert(0, str(ROOT))
    from server.core import P, engine

    url = engine.url
    check(
        (url.host, url.port, url.database, url.username) == (HOST, PORT, DB, "lab")
        and not url.query,
        "仅支持联测本机 lab 库",
    )
    return P, engine


def manage(disable=False):
    project, engine = admin()
    marker = "labtraining local reader / " + project
    shadow = None
    check(not LOCAL.is_symlink() and not ENV.is_symlink(), "拒绝符号链接")
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    check(not (LOCAL.stat().st_mode & 0o077), "请先检查 .local 权限，应为 0700")
    try:
        with engine.begin() as c, c.connection.driver_connection.cursor() as cur:
            run = cur.execute
            run("SET LOCAL search_path=pg_catalog")
            check(
                run("SELECT current_user,current_database()").fetchone() == ("lab", DB),
                "连接目标不符",
            )
            check(
                run("SELECT 1 FROM public.projects WHERE id=%s", (project,)).fetchone(),
                "找不到指定项目",
            )
            run("SELECT pg_advisory_xact_lock(92026817)")
            existing = run(
                "SELECT shobj_description(oid,'pg_authid') FROM pg_roles WHERE rolname=%s",
                (ROLE,),
            ).fetchone()
            schema = run(
                "SELECT obj_description(oid,'pg_namespace') FROM pg_namespace WHERE nspname='training_reader'"
            ).fetchone()
            check(
                all(row is None or row == (marker,) for row in (existing, schema)),
                "已有同名角色或视图空间，项目归属不符，未更改",
            )
            if disable:
                check(existing, "未开通过本项目的只读账号")
                run("ALTER ROLE lab_training_reader NOLOGIN PASSWORD NULL")
                run(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename=%s AND datname=current_database()",
                    (ROLE,),
                )
            else:
                if not existing:
                    run("CREATE ROLE lab_training_reader NOLOGIN")
                    run(
                        sql.SQL("COMMENT ON ROLE lab_training_reader IS {}").format(
                            sql.Literal(marker)
                        )
                    )
                if not schema:
                    run("CREATE SCHEMA training_reader")
                    run(
                        sql.SQL("COMMENT ON SCHEMA training_reader IS {}").format(
                            sql.Literal(marker)
                        )
                    )
                password = secrets.token_urlsafe(36)
                verifier = cur.connection.pgconn.encrypt_password(
                    password.encode(), ROLE.encode(), b"scram-sha-256"
                ).decode()
                run(
                    sql.SQL("""ALTER ROLE lab_training_reader LOGIN NOINHERIT NOSUPERUSER NOCREATEROLE
                   NOCREATEDB NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 4 PASSWORD {}""").format(
                        sql.Literal(verifier)
                    )
                )
                for setting in (
                    "default_transaction_read_only=on",
                    "statement_timeout='30s'",
                    "idle_in_transaction_session_timeout='60s'",
                    "search_path=pg_catalog,training_reader",
                ):
                    run("ALTER ROLE lab_training_reader IN DATABASE lab SET " + setting)
                run(
                    "REVOKE ALL ON SCHEMA training_reader FROM PUBLIC,lab_training_reader"
                )
                run("GRANT USAGE ON SCHEMA training_reader TO lab_training_reader")
                for name, body in VIEWS.items():
                    view = sql.Identifier("training_reader", name)
                    run(
                        sql.SQL(
                            "CREATE OR REPLACE VIEW {} WITH (security_barrier=true) AS "
                            + body
                        ).format(view, project=sql.Literal(project))
                    )
                    run(
                        sql.SQL(
                            "REVOKE ALL ON {} FROM PUBLIC,lab_training_reader"
                        ).format(view)
                    )
                    run(
                        sql.SQL("GRANT SELECT ON {} TO lab_training_reader").format(view)
                    )
                run("SET LOCAL ROLE lab_training_reader")
                verify_acl(cur)
                with tempfile.NamedTemporaryFile(
                    "w", dir=LOCAL, prefix=".reader-", delete=False
                ) as out:
                    shadow = Path(out.name)
                    os.fchmod(out.fileno(), 0o600)
                    out.write(
                        f"PGHOST={HOST}\nPGPORT={PORT}\nPGDATABASE={DB}\nPGUSER={ROLE}\nPGPASSWORD={password}\n"
                    )
                    out.flush()
                    os.fsync(out.fileno())
        if disable:
            ENV.unlink(missing_ok=True)
            print("联测只读角色已暂停，本机只读凭据已清除。")
        else:
            os.replace(shadow, ENV)
    finally:
        if shadow:
            shadow.unlink(missing_ok=True)


def verify_acl(cur):
    scalar = lambda q: cur.execute(q).fetchone()[0]
    check(scalar("SELECT current_user") == ROLE, "身份不符")
    check(
        not scalar("""SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
           OR EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid)
           FROM pg_roles r WHERE rolname=current_user"""),
        "只读角色存在额外权限",
    )
    check(
        not scalar("""SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
          AND (has_table_privilege(c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
               OR has_any_column_privilege(c.oid,'SELECT,INSERT,UPDATE,REFERENCES')))"""),
        "角色可以访问业务原表",
    )
    check(
        not scalar("""SELECT has_database_privilege(current_database(),'CREATE')
          OR has_schema_privilege('public','CREATE') OR has_schema_privilege('training_reader','CREATE')"""),
        "角色拥有建表权限",
    )
    accessible = cur.execute("""SELECT c.relname,c.relkind,coalesce(c.reloptions @> ARRAY['security_barrier=true'],false),
        has_table_privilege(c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='training_reader' AND has_table_privilege(c.oid,'SELECT')""").fetchall()
    check(
        set(accessible) == {(view, "v", True, False) for view in VIEWS},
        "视图或权限不符合白名单",
    )


def verify():
    check(
        not ENV.is_symlink()
        and ENV.is_file()
        and ENV.stat().st_uid == os.getuid()
        and stat.S_IMODE(ENV.stat().st_mode) == 0o600,
        "只读凭据不存在或权限不是 0600",
    )
    cfg = dotenv_values(ENV, interpolate=False)
    check(
        [cfg.get(k) for k in ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER")]
        == [HOST, str(PORT), DB, ROLE],
        "只读连接配置不符",
    )
    with (
        psycopg.connect(
            host=HOST,
            port=PORT,
            dbname=DB,
            user=ROLE,
            password=cfg["PGPASSWORD"],
            connect_timeout=5,
            autocommit=True,
        ) as db,
        db.cursor() as cur,
    ):
        verify_acl(cur)
        check(
            cur.execute("SHOW transaction_read_only").fetchone() == ("on",),
            "未默认启用只读事务",
        )
        for name in VIEWS:
            cur.execute(
                sql.SQL("SELECT * FROM {} LIMIT 1").format(
                    sql.Identifier("training_reader", name)
                )
            )
        for table in (
            "users",
            "audit",
            "logins",
            "submissions",
            "drafts",
            "files",
            "evaluations",
        ):
            try:
                cur.execute(
                    sql.SQL("SELECT * FROM {} LIMIT 0").format(
                        sql.Identifier("public", table)
                    )
                )
            except psycopg.errors.InsufficientPrivilege:
                continue
            raise RuntimeError("原始表权限验证失败")
        # Verify actual grants also deny writes independently of the session read-only default.
        try:
            with db.transaction():
                cur.execute("SET TRANSACTION READ WRITE")
                cur.execute(
                    "UPDATE training_reader.profiles SET position=position WHERE false"
                )
        except psycopg.errors.InsufficientPrivilege:
            pass
        else:
            raise RuntimeError("写权限验证失败")
        print("通过：8 个限定项目的只读视图，原表访问和业务写入均被拒绝。")


def fixtures():
    """Administrator-only verification using synthetic rows in a rolled-back transaction."""
    project, engine = admin()
    suffix = secrets.token_hex(12)
    with (
        engine.connect() as c,
        c.begin() as tx,
        c.connection.driver_connection.cursor() as cur,
    ):
        run = cur.execute
        org = run(
            "SELECT organization_id FROM public.projects WHERE id=%s", (project,)
        ).fetchone()[0]
        k, v = run(
            "SELECT id,version FROM public.courses WHERE project_id=%s LIMIT 1",
            (project,),
        ).fetchone()
        run(
            "INSERT INTO public.projects(id,organization_id,name) VALUES(%s,%s,'fixture')",
            (suffix, org),
        )
        run(
            "INSERT INTO public.courses(project_id,id,title,lesson_date,deadline) VALUES(%s,%s,'test',current_date,now())",
            (suffix, k),
        )
        run("INSERT INTO public.forms VALUES(%s,%s,1,'{}','{}')", (suffix, k))
        for p in [project, suffix]:
            u = p + suffix
            run(
                "INSERT INTO public.users(id,project_id,login,name,roles) VALUES(%s,%s,%s,'test','{student}')",
                (u, p, u),
            )
            run(
                "INSERT INTO public.enrollments(project_id,course_id,user_id) VALUES(%s,%s,%s)",
                (p, k, u),
            )
            for n in (1, 2, 3):
                s = u + str(n)
                run(
                    """INSERT INTO public.submissions(id,project_id,course_id,user_id,mock,version,schema_version,
                       answers,submitted_at,receipt,request_id) VALUES(%s,%s,%s,%s,%s,%s,%s,'{}',now(),%s,%s)""",
                    (s, p, k, u, n == 3, n, v if p == project else 1, s, s),
                )
                run(
                    """INSERT INTO public.files(id,project_id,course_id,user_id,mock,field,name,size,sha256,status)
                       VALUES(%s,%s,%s,%s,%s,'history','demo',0,'','ready')""",
                    (s, p, k, u, n == 3),
                )
                # Avoid advancing production identity sequences even inside the rolled-back fixture.
                mid = -1 - secrets.randbits(60)
                run(
                    "INSERT INTO public.agent_imports VALUES (%s,'DSH','demo','done')",
                    (s,),
                )
                run(
                    "INSERT INTO public.agent_sessions(id,import_id) VALUES (%s,%s)",
                    (s, s),
                )
                run(
                    "INSERT INTO public.agent_messages(id,session_id,seq,role,content) OVERRIDING SYSTEM VALUE VALUES(%s,%s,0,'user','test')",
                    (mid, s),
                )
                run(
                    "INSERT INTO public.agent_tool_calls(id,message_id,name) OVERRIDING SYSTEM VALUE VALUES(%s,%s,'demo')",
                    (mid, mid),
                )
                run("INSERT INTO public.agent_metrics VALUES (%s,'{}')", (s,))
                if n != 1:
                    run("INSERT INTO public.attachments VALUES(%s,%s)", (s, s))
        run("SET LOCAL ROLE lab_training_reader")
        ids = [project + suffix, suffix * 2]
        got = run(
            "SELECT student_id,version,is_latest FROM training_reader.works WHERE student_id=ANY(%s) ORDER BY version",
            (ids,),
        ).fetchall()
        check(
            got == [(ids[0], 1, False), (ids[0], 2, True)],
            "项目、模拟或版本隔离验证失败",
        )
        check(
            run(
                "SELECT student_id FROM training_reader.profiles WHERE student_id=ANY(%s)",
                (ids,),
            ).fetchall()
            == [(ids[0],)],
            "档案隔离失败",
        )
        check(
            run(
                "SELECT file_id FROM training_reader.files WHERE file_id=ANY(%s)",
                ([u + str(n) for u in ids for n in (1, 2, 3)],),
            ).fetchall()
            == [(ids[0] + "2",)],
            "文件隔离失败",
        )
        check(
            run(
                """SELECT s.session_id FROM training_reader.sessions AS s
                  JOIN training_reader.metrics USING(session_id)
                  JOIN training_reader.messages USING(session_id)
                  JOIN training_reader.tool_calls USING(message_id)
                  WHERE s.session_id=ANY(%s)""",
                ([u + str(n) for u in ids for n in (1, 2, 3)],),
            ).fetchall()
            == [(ids[0] + "2",)],
            "会话明细隔离失败",
        )
        tx.rollback()
    print(
        "通过：合成记录证明跨项目、模拟、未挂接文件、会话明细及版本过滤有效，测试事务已回滚。"
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="本机 lab 数据库的项目只读视图")
    cli.add_argument("mode", choices=("install", "verify", "test", "disable"))
    mode = cli.parse_args().mode
    try:
        if mode in ("install", "disable"):
            manage(mode == "disable")
        if mode != "disable":
            verify()
        if mode == "test":
            fixtures()
    except Exception as exc:  # noqa: BLE001 -- avoid leaking driver details
        # Do not echo driver exceptions, queries, connection URLs or parameters.
        print("只读访问检查失败，未输出凭据。", type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None
