#!/usr/bin/env python3
"""Seed SYNTHETIC patients/samples for the ACL tests (idempotent; accession prefix ACL26-).
 - 3 patients only in U1 (last name SYN-A-00n, accession ACL26-A-000n, 1 analysis in U1)
 - 3 patients only in U2 (SYN-B-00n, ACL26-B-000n, analysis in U2)
 - 1 patient with no sample (SYN-N-001)
 Rationale: in labsim seed 42 every one of the 30 patients has samples in every section, so scope filtering
 can't be observed without patients that exist in exactly one section.
Usage: seed_acl_data.py --psql "psql -X" --units-file test_units.json   (--remove deletes them again)"""
import argparse, json, shlex, subprocess, sys

ap = argparse.ArgumentParser()
ap.add_argument("--psql", default="psql -X"); ap.add_argument("--units-file", default="/workspace/trial-site-macmini/isolation/m1m2/test_units.json")
ap.add_argument("--remove", action="store_true")
a = ap.parse_args(); psql = shlex.split(a.psql)
u = json.load(open(a.units_file))
def run(sql):
    r = subprocess.run(psql + ["-q", "-At", "-v", "ON_ERROR_STOP=1"], input=sql, capture_output=True, text=True)
    if r.returncode: sys.exit("psql failed: " + r.stderr[:400])
    return r.stdout.strip()

if a.remove:
    run("""BEGIN;
    DELETE FROM clinlims.analysis WHERE sampitem_id IN (SELECT si.id FROM clinlims.sample_item si JOIN clinlims.sample s ON s.id=si.samp_id WHERE s.accession_number LIKE 'ACL26-%');
    DELETE FROM clinlims.sample_human WHERE samp_id IN (SELECT id FROM clinlims.sample WHERE accession_number LIKE 'ACL26-%');
    DELETE FROM clinlims.sample_item WHERE samp_id IN (SELECT id FROM clinlims.sample WHERE accession_number LIKE 'ACL26-%');
    DELETE FROM clinlims.sample WHERE accession_number LIKE 'ACL26-%';
    DELETE FROM clinlims.patient WHERE person_id IN (SELECT id FROM clinlims.person WHERE last_name LIKE 'SYN-_-00_');
    DELETE FROM clinlims.person WHERE last_name LIKE 'SYN-_-00_';
    COMMIT;"""); print("removed"); sys.exit(0)

blocks = []
for grp, sec in (("A", u["U1"]), ("B", u["U2"])):
    for n in (1, 2, 3):
        acc = f"ACL26-{grp}-{n:04d}"; ln = f"SYN-{grp}-{n:03d}"
        blocks.append(f"""DO $$ DECLARE pid numeric; perid numeric; sid numeric; siid numeric; tmpl_s numeric; tmpl_si numeric; tmpl_an numeric; tid numeric; BEGIN
 IF EXISTS (SELECT 1 FROM clinlims.sample WHERE accession_number='{acc}') THEN RETURN; END IF;
 SELECT an.id, an.sampitem_id, si.samp_id INTO tmpl_an, tmpl_si, tmpl_s FROM clinlims.analysis an JOIN clinlims.sample_item si ON si.id=an.sampitem_id
   WHERE an.test_sect_id={sec} AND an.status_id IS NOT NULL ORDER BY an.id LIMIT 1;
 SELECT id INTO tid FROM clinlims.test WHERE test_section_id={sec} AND is_active='Y' ORDER BY id LIMIT 1;
 perid:=nextval('clinlims.person_seq'); pid:=nextval('clinlims.patient_seq'); sid:=nextval('clinlims.sample_seq'); siid:=nextval('clinlims.sample_item_seq');
 INSERT INTO clinlims.person(id,last_name,first_name,lastupdated) VALUES (perid,'{ln}','Synthetic{grp}{n}',now());
 INSERT INTO clinlims.patient(id,person_id,gender,birth_date,entered_birth_date,national_id,lastupdated,is_merged)
   VALUES (pid,perid,'{'M' if n%2 else 'F'}','1980-01-0{n}','0{n}/01/1980','SYN{grp}{n:05d}',now(),false);
 INSERT INTO clinlims.sample(id,accession_number,domain,revision,entered_date,received_date,status,lastupdated,status_id,is_confirmation,sys_user_id)
   SELECT sid,'{acc}',domain,revision,now(),now(),status,now(),status_id,false,NULL FROM clinlims.sample WHERE id=tmpl_s;
 INSERT INTO clinlims.sample_item(id,sort_order,samp_id,typeosamp_id,lastupdated,status_id)
   SELECT siid,sort_order,sid,typeosamp_id,now(),status_id FROM clinlims.sample_item WHERE id=tmpl_si;
 INSERT INTO clinlims.analysis(id,sampitem_id,test_sect_id,test_id,revision,status,analysis_type,lastupdated,status_id,is_reportable)
   SELECT nextval('clinlims.analysis_seq'),siid,{sec},tid,revision,status,analysis_type,now(),status_id,is_reportable FROM clinlims.analysis WHERE id=tmpl_an;
 INSERT INTO clinlims.sample_human(id,samp_id,patient_id,lastupdated) VALUES (nextval('clinlims.sample_human_seq'),sid,pid,now());
END $$;""")
blocks.append("""DO $$ DECLARE pid numeric; perid numeric; BEGIN
 IF EXISTS (SELECT 1 FROM clinlims.person WHERE last_name='SYN-N-001') THEN RETURN; END IF;
 perid:=nextval('clinlims.person_seq'); pid:=nextval('clinlims.patient_seq');
 INSERT INTO clinlims.person(id,last_name,first_name,lastupdated) VALUES (perid,'SYN-N-001','SyntheticN1',now());
 INSERT INTO clinlims.patient(id,person_id,gender,birth_date,entered_birth_date,national_id,lastupdated,is_merged) VALUES (pid,perid,'F','1990-02-02','02/02/1990','SYNN00001',now(),false);
END $$;""")
run("BEGIN;\n" + "\n".join(blocks) + "\nCOMMIT;")
print(run("select p.accession_number||'/'||coalesce((select string_agg(distinct a.test_sect_id::text,',') from clinlims.sample_item si join clinlims.analysis a on a.sampitem_id=si.id where si.samp_id=p.id),'-') from clinlims.sample p where accession_number like 'ACL26-%' order by 1"))
