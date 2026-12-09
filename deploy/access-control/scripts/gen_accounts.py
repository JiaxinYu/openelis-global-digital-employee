#!/usr/bin/env python3
"""Idempotent generator for the synthetic ACL test accounts (M1).

* Passwords are random (OE MINN rule) and written ONLY to the creds file (chmod 600, login=password).
  Nothing secret is ever printed.  Re-running keeps existing passwords and only adds missing accounts.
* All personal accounts: user_time_out=15 (D6), password expiry = today + 90 days (recommended value).
* U1/U2 = the two test sections with the most synthetic samples (seed 42), unless --u1/--u2 given.

Usage:  gen_accounts.py [--psql "psql -X"] [--creds FILE] [--units-out FILE] [--u1 ID --u2 ID]
For a container DB use e.g.  --psql "docker exec -i oe-full-db.openelis.org-1 psql -X -U admin -d clinlims"
"""
import argparse, json, os, re, secrets, shlex, string, subprocess, sys

ROLE = {"admin": 1, "usermgr": 2, "reception": 4, "results": 5, "reports": 7, "validation": 10}
# login -> (first, last, global_roles, lab_unit('U1'|'U2'|'ALL'|None), lab_roles, is_admin)
ACCOUNTS = {
    "acl_mt_a":      ("Tech", "A", [5, 10], "U1", [5, 10], "N"),
    "acl_mt_b":      ("Tech", "B", [5, 10], "U2", [5, 10], "N"),
    "acl_rcp_r":     ("Reception", "R", [4], "U1", [4], "N"),
    "acl_nounit_c":  ("NoUnit", "C", [5, 10], None, [], "N"),
    "acl_admin_m":   ("Admin", "M", [1, 2, 4, 5, 10, 7, 11, 12, 71, 72, 73], None, [], "Y"),
    "acl_rpt_a":     ("Report", "A", [7], "U1", [7], "N"),
    "acl_tmo_t":     ("Timeout", "T", [5, 10], "U1", [5, 10], "N"),   # throw-away account for the session-timeout test
    "acl_guard_t1":  ("Guard", "T1", [5, 10, 7], "U1", [5, 10, 7], "N"),   # dedicated subject for guardrail suspension tests (system harness)
    "acl_guard_t2":  ("Guard", "T2", [5, 10, 7], "U1", [5, 10, 7], "N"),
    "acl_demo":      ("Demo", "Clone", [4, 5, 10, 7], "ALL", [4, 5, 10, 7], "N"),  # stand-in for the shared DEMO login
}


def gen_password():
    al = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(al) for _ in range(14)) + secrets.choice("!$#%") + secrets.choice(string.digits)
        if re.search("[a-z]", pw) and re.search("[A-Z]", pw) and re.search(r"\d", pw):
            return pw


def bcrypt_hash(pw):
    try:
        import bcrypt
        return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(10)).decode().replace("$2b$", "$2a$")
    except ImportError:
        out = subprocess.run(["htpasswd", "-bnBC", "10", "", pw], capture_output=True, text=True, check=True).stdout
        return out.strip().lstrip(":").replace("$2y$", "$2a$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--psql", default="psql -X")
    ap.add_argument("--creds", default="/workspace/trial-site-macmini/isolation/m1m2/test_accounts.creds")
    ap.add_argument("--units-out", default="/workspace/trial-site-macmini/isolation/m1m2/test_units.json")
    ap.add_argument("--u1"); ap.add_argument("--u2")
    a = ap.parse_args()
    psql = shlex.split(a.psql)

    def q(sql, inp=None):
        r = subprocess.run(psql + ["-At", "-v", "ON_ERROR_STOP=1"] + (["-c", sql] if inp is None else []),
                           input=inp, capture_output=True, text=True)
        if r.returncode:
            sys.exit("psql failed: " + r.stderr.strip()[:300])
        return r.stdout.strip()

    if a.u1 and a.u2:
        u1, u2 = a.u1, a.u2
    else:
        rows = q("select ts.id from clinlims.test_section ts join clinlims.test t on t.test_section_id=ts.id "
                 "join clinlims.analysis an on an.test_id=t.id join clinlims.sample_item si on si.id=an.sampitem_id "
                 "join clinlims.sample_human sh on sh.samp_id=si.samp_id where ts.parent_test_section is null "
                 "group by 1 having count(distinct sh.patient_id)>=2 order by count(distinct sh.samp_id) desc limit 2").split()
        if len(rows) < 2:
            sys.exit("need two test sections with samples")
        u1, u2 = rows
    names = {r.split("|")[0]: r.split("|")[1] for r in q(f"select id||'|'||name from clinlims.test_section where id in ({int(u1)},{int(u2)})").split("\n")}
    json.dump({"U1": u1, "U1_name": names[u1], "U2": u2, "U2_name": names[u2]}, open(a.units_out, "w"), indent=1)

    existing = {}
    if os.path.exists(a.creds):
        for ln in open(a.creds):
            if "=" in ln:
                k, v = ln.rstrip("\n").split("=", 1); existing[k] = v
    new = {k: gen_password() for k in ACCOUNTS if k not in existing}
    pw = {**existing, **new}
    if new:  # append only; file is created 600 before any secret is written
        fd = os.open(a.creds, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            for k, v in new.items():
                f.write(f"{k}={v}\n")
    os.chmod(a.creds, 0o600)

    sql = ["BEGIN;"]
    for login, (fn, ln, groles, unit, lroles, adm) in ACCOUNTS.items():
        h = bcrypt_hash(pw[login]) if login in new else None
        unit_id = {"U1": u1, "U2": u2, "ALL": "AllLabUnits", None: None}[unit]
        hs = f"'{h}'" if h else "NULL"
        sql.append(f"""DO $$ DECLARE sid numeric; lid numeric; mapid numeric; h text := {hs}; BEGIN
  SELECT id INTO sid FROM clinlims.system_user WHERE login_name='{login}';
  IF sid IS NULL THEN sid:=nextval('clinlims.system_user_seq');
    INSERT INTO clinlims.system_user(id,login_name,first_name,last_name,initials,is_active,is_employee,lastupdated)
    VALUES (sid,'{login}','{fn}','{ln}','{fn[0]}{ln[0]}','Y','N',now());
  ELSE UPDATE clinlims.system_user SET is_active='Y' WHERE id=sid AND NOT EXISTS
       (SELECT 1 FROM clinlims.login_user WHERE login_name='{login}' AND account_disabled='Y'); END IF;
  SELECT id INTO lid FROM clinlims.login_user WHERE login_name='{login}';
  IF lid IS NULL THEN lid:=nextval('clinlims.login_user_seq');
    INSERT INTO clinlims.login_user(id,login_name,password,password_expired_dt,account_locked,account_disabled,is_admin,user_time_out,last_updated)
    VALUES (lid,'{login}',h,current_date+90,'N','N','{adm}','15',now());
  ELSE UPDATE clinlims.login_user SET is_admin='{adm}', user_time_out='15',
       password=COALESCE(h,password), password_expired_dt=CASE WHEN h IS NULL THEN password_expired_dt ELSE current_date+90 END WHERE id=lid; END IF;
  DELETE FROM clinlims.system_user_role WHERE system_user_id=sid;
  INSERT INTO clinlims.system_user_role(system_user_id,role_id) SELECT sid, unnest(ARRAY{groles}::int[]);""")
        if unit_id:
            sql.append(f"""  SELECT lab_unit_role_map_id INTO mapid FROM clinlims.lab_unit_roles WHERE system_user_id=sid LIMIT 1;
  IF mapid IS NULL THEN mapid:=nextval('clinlims.lab_unit_role_map_lab_unit_role_map_id_seq');
    INSERT INTO clinlims.lab_unit_role_map(lab_unit_role_map_id,lab_unit) VALUES (mapid,'{unit_id}');
    INSERT INTO clinlims.user_lab_unit_roles(system_user_id,last_updated) VALUES (sid,now()) ON CONFLICT DO NOTHING;
    INSERT INTO clinlims.lab_roles... ;
  END IF;""".replace("INSERT INTO clinlims.lab_roles... ;", "INSERT INTO clinlims.lab_unit_roles(system_user_id,lab_unit_role_map_id) VALUES (sid,mapid);"))
            sql.append(f"""  UPDATE clinlims.lab_unit_role_map SET lab_unit='{unit_id}' WHERE lab_unit_role_map_id=mapid;
  DELETE FROM clinlims.lab_roles WHERE lab_unit_role_map_id=mapid;
  INSERT INTO clinlims.lab_roles(lab_unit_role_map_id,role) SELECT mapid, unnest(ARRAY{lroles}::int[]);""")
        sql.append("END $$;")
    sql.append("COMMIT;")
    q(None, "\n".join(sql)) if False else None
    r = subprocess.run(psql + ["-q", "-v", "ON_ERROR_STOP=1"], input="\n".join(sql), capture_output=True, text=True)
    if r.returncode:
        sys.exit("apply failed: " + r.stderr.strip()[:400])
    print(f"accounts ensured: {', '.join(ACCOUNTS)} (U1={u1}/{names[u1]}, U2={u2}/{names[u2]}); new passwords written: {len(new)} -> {a.creds}")


if __name__ == "__main__":
    main()
