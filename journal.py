"""Durable SQLite checkpoint/index. CSV is the portable authoritative ledger.
A crash between CSV fsync and SQLite commit is repaired by indexing the CSV.
"""
import sqlite3,json,threading,csv
from pathlib import Path
_lock=threading.RLock()
def connect(d):
    db=sqlite3.connect(Path(d)/'checkpoints.sqlite',timeout=20)
    db.execute('PRAGMA journal_mode=WAL'); db.execute('PRAGMA synchronous=FULL')
    db.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT,id TEXT,payload TEXT,seq INTEGER PRIMARY KEY AUTOINCREMENT)')
    db.execute('CREATE INDEX IF NOT EXISTS rec_kind_id ON records(kind,id,seq)')
    db.execute('CREATE TABLE IF NOT EXISTS extraction (id TEXT PRIMARY KEY, path TEXT, identity TEXT, state TEXT DEFAULT "ready")')
    if 'state' not in [x[1] for x in db.execute('PRAGMA table_info(extraction)')]: db.execute('ALTER TABLE extraction ADD COLUMN state TEXT DEFAULT "ready"')
    db.execute('CREATE TABLE IF NOT EXISTS fingerprints(kind TEXT PRIMARY KEY,size INTEGER,mtime INTEGER)')
    return db

def fingerprint(p):
    try:s=p.stat();return s.st_size,s.st_mtime_ns
    except FileNotFoundError:return 0,0

def sync(db,p):
    kind=p.name; mark=fingerprint(p)
    if db.execute('SELECT size,mtime FROM fingerprints WHERE kind=?',(kind,)).fetchone()==mark:return
    db.execute('DELETE FROM records WHERE kind=?',(kind,))
    if p.is_file():
        with p.open(encoding='utf8',newline='') as f:
            db.executemany('INSERT INTO records(kind,id,payload) VALUES(?,?,?)',((kind,str(r.get('id','')),json.dumps(r,ensure_ascii=False)) for r in csv.DictReader(f)))
    db.execute('INSERT OR REPLACE INTO fingerprints VALUES(?,?,?)',(kind,*mark))

def add(d,kind,rows,before=None):
    p=Path(d)/kind
    with _lock:
        db=connect(d)
        try:
            with db:
                if before is not None and db.execute('SELECT size,mtime FROM fingerprints WHERE kind=?',(kind,)).fetchone()==before:
                    db.executemany('INSERT INTO records(kind,id,payload) VALUES(?,?,?)',[(kind,str(r.get('id','')),json.dumps(r,ensure_ascii=False)) for r in rows])
                    db.execute('INSERT OR REPLACE INTO fingerprints VALUES(?,?,?)',(kind,*fingerprint(p)))
                else:sync(db,p)
        finally:db.close()

def latest(d,kind):
    p=Path(d)/kind
    if not p.is_file():return []
    with _lock:
        db=connect(d)
        try:
            with db:sync(db,p)
            return [json.loads(x[0]) for x in db.execute('SELECT payload FROM records WHERE kind=? AND seq IN (SELECT MAX(seq) FROM records WHERE kind=? GROUP BY id) ORDER BY seq',(kind,kind))]
        finally:db.close()

def extraction(d,id,path=None,identity=None,state='ready'):
    with _lock:
        db=connect(d)
        try:
            if path is not None:
                with db: db.execute('INSERT OR REPLACE INTO extraction VALUES(?,?,?,?)',(str(id),str(path),identity,state))
            else: return db.execute('SELECT path,identity,state FROM extraction WHERE id=?',(str(id),)).fetchone()
        finally: db.close()
