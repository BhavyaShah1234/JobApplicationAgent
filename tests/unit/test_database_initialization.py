"""Parallel workers must not race on schema creation or additive migrations."""
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from jobagent import db


@pytest.mark.parametrize('existing_schema',[False,True])
def test_parallel_database_open_migrates_once(tmp_path,existing_schema):
    path=tmp_path/'jobs.sqlite'
    if existing_schema:
        with sqlite3.connect(path) as connection:
            connection.executescript(db.SCHEMA)
    start=threading.Barrier(8,timeout=10)

    def open_worker(_):
        start.wait()
        connection=db.connect(path)
        try:
            return (
                {r[1] for r in connection.execute('PRAGMA table_info(applications)')},
                connection.execute('PRAGMA foreign_keys').fetchone()[0],
                connection.execute("SELECT COUNT(*) FROM schema_migrations WHERE version='relationships_v1'").fetchone()[0],
            )
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(open_worker,range(8)))
    assert all('ats_scores' in columns and foreign_keys==1 and versions==1 for columns,foreign_keys,versions in results)


def schema_names(path):
    connection=sqlite3.connect(path)
    try:
        return {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    finally:
        connection.close()


# Valid until it is executed, and last: every earlier statement of the script has already run when it fails.
BROKEN='\nCREATE TABLE IF NOT EXISTS broken_addition (id INTEGER, id INTEGER);\n'


def test_failed_schema_bootstrap_leaves_nothing_and_can_be_retried(tmp_path,monkeypatch):
    path=tmp_path/'jobs.sqlite'
    with monkeypatch.context() as patch:
        patch.setattr(db,'SCHEMA',db.SCHEMA+BROKEN)
        with pytest.raises(sqlite3.OperationalError,match='duplicate column'):
            db.connect(path)
    assert schema_names(path)==set()
    connection=db.connect(path)
    try:
        assert connection.execute('SELECT COUNT(*) FROM schema_migrations').fetchone()[0]==1
    finally:
        connection.close()


def test_failed_additive_schema_keeps_existing_data_and_adds_nothing(tmp_path,monkeypatch):
    path=tmp_path/'jobs.sqlite'
    connection=db.connect(path)
    with connection:
        connection.execute("INSERT INTO kv(key,value) VALUES ('kept','value')")
    connection.close()
    before=schema_names(path)
    addition='\nCREATE TABLE IF NOT EXISTS later_addition (id INTEGER);\n'
    with monkeypatch.context() as patch:
        patch.setattr(db,'SCHEMA',db.SCHEMA+addition+BROKEN)
        with pytest.raises(sqlite3.OperationalError,match='duplicate column'):
            db.connect(path)
    assert schema_names(path)==before
    with monkeypatch.context() as patch:
        patch.setattr(db,'SCHEMA',db.SCHEMA+addition)
        connection=db.connect(path)
    try:
        assert connection.execute("SELECT value FROM kv WHERE key='kept'").fetchone()[0]=='value'
        assert 'later_addition' in schema_names(path)
    finally:
        connection.close()


def test_every_schema_object_is_covered_by_the_presence_check(tmp_path,monkeypatch):
    """An object the check cannot see would be skipped on a database that has all the others."""
    path=tmp_path/'jobs.sqlite'
    connection=sqlite3.connect(path)
    connection.executescript(db.SCHEMA)
    connection.close()
    for name in sorted(schema_names(path)):
        connection=sqlite3.connect(path)
        kind=connection.execute('SELECT type FROM sqlite_master WHERE name=?',(name,)).fetchone()[0]
        connection.execute(f'DROP {kind.upper()} {name}')
        connection.commit()
        try:
            db.create_schema(connection)
        finally:
            connection.close()
        assert name in schema_names(path),name


def test_fresh_database_open_waits_for_another_writer(tmp_path):
    path=tmp_path/'jobs.sqlite'
    writer=sqlite3.connect(path,isolation_level=None,check_same_thread=False)
    writer.execute('BEGIN IMMEDIATE')
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            opening=pool.submit(lambda:db.connect(path).close())
            time.sleep(0.5)
            waiting=not opening.done()
            writer.execute('COMMIT')
            opening.result(timeout=30)
        assert waiting
    finally:
        writer.close()
    assert 'applications' in schema_names(path)


def test_initialized_database_open_does_not_require_a_write_lock(tmp_path,monkeypatch):
    path=tmp_path/'jobs.sqlite'
    writer=db.connect(path)
    writer.execute("INSERT INTO kv(key,value) VALUES ('uncommitted','value')")
    real_connect=sqlite3.connect
    monkeypatch.setattr(sqlite3,'connect',lambda *a,**kw:real_connect(*a,**(kw|{'timeout':0.1})))
    try:
        reader=db.connect(path)
        try:
            assert reader.execute("SELECT value FROM kv WHERE key='uncommitted'").fetchone() is None
        finally:
            reader.close()
    finally:
        writer.rollback()
        writer.close()
