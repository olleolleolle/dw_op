"""The /admin pages, on an SQLite file built from the models."""

import logging
import re

import pytest
import werkzeug.security
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from dw_op import collation, create_app
from dw_op.models import Award, Base, Person, Persona, Reign, Title
from tests import sample_data

USERS = (
    ('signet', werkzeug.security.generate_password_hash('secret'), 'Signet', 'signet@example.org'),
    ('herald', werkzeug.security.generate_password_hash('secret'), 'Herald', 'herald@example.org'),
)


@pytest.fixture
def database(tmp_path):
    url = 'sqlite:///%s' % (tmp_path / 'op.sqlite')
    engine = collation.install(create_engine(url))
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        sample_data.load(session)
        session.commit()
    yield url, engine
    engine.dispose()


def make_app(url, **config):
    return create_app({'TESTING': True, 'SECRET_KEY': 'test', 'DB_URL': url, 'USERS': USERS,
                       'ADMIN_USERS': ('signet',), **config})


@pytest.fixture
def app(database):
    app = make_app(database[0])
    yield app
    app.extensions['dw_op_admin_engine'].dispose()


@pytest.fixture
def editor(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session['username'] = 'signet'
    return client


def rows(engine, statement):
    with Session(engine) as session:
        return session.execute(statement).all()


def csrf_token(client, path):
    page = client.get(path)
    assert page.status_code == 200, page.status_code
    return re.search(r'name="csrf_token" type="hidden" value="([^"]+)"', page.get_data(as_text=True)).group(1)


def test_no_admin_without_admin_users(database):
    app = make_app(database[0], ADMIN_USERS=())

    assert not [rule for rule in app.url_map.iter_rules() if rule.rule.startswith('/admin')]
    assert app.test_client().get('/admin/').status_code != 200


@pytest.mark.parametrize('username', [None, 'herald', 'nobody'])
def test_admin_needs_an_admin_login(app, username):
    client = app.test_client()
    if username:
        with client.session_transaction() as session:
            session['username'] = username

    for path in ('/admin/', '/admin/admin_awards/', '/admin/admin_personae/edit/?id=70'):
        page = client.get(path)
        assert page.status_code == 302
        assert page.headers['Location'].startswith('/login?next=')


def test_disable_auth_does_not_open_admin(database):
    app = make_app(database[0], DISABLE_AUTH=True)

    assert app.test_client().get('/admin/admin_awards/').status_code == 302


@pytest.mark.parametrize('path', [
    '/admin/', '/admin/admin_personae/', '/admin/admin_people/', '/admin/admin_awards/',
    '/admin/admin_award_types/', '/admin/admin_groups/', '/admin/admin_award_categories/',
    '/admin/admin_crowns/', '/admin/admin_events/', '/admin/admin_reigns/', '/admin/admin_regions/',
    '/admin/admin_scribes/', '/admin/admin_scroll_status/', '/admin/admin_titles/',
    '/admin/admin_personae/edit/?id=70', '/admin/admin_people/edit/?id=7', '/admin/admin_awards/edit/?id=1',
    '/admin/admin_awards/new/', '/admin/admin_personae/new/', '/admin/admin_reigns/edit/?id=1',
])
def test_every_page_opens(editor, path):
    assert editor.get(path).status_code == 200


def test_search_finds_personae_without_regard_to_case_or_accents(editor, database):
    url, engine = database
    with engine.begin() as conn:
        conn.execute(text("UPDATE personae SET name = 'Ælfwynn Åström' WHERE id = 70"))

    html = editor.get('/admin/admin_personae/?search=astrom').get_data(as_text=True)

    assert 'Ælfwynn Åström' in html and 'Aelfric' not in html


def test_save_needs_the_csrf_token(editor, database):
    page = editor.post('/admin/admin_scribes/new/', data={'name': 'No Token'})

    assert page.status_code == 200
    assert rows(database[1], select(Award.id).where(Award.id > 100)) == []
    assert 'No Token' not in [row.name for row in rows(database[1], text('SELECT name FROM scribes'))]


def test_new_record_gets_the_next_id(editor, database, caplog):
    token = csrf_token(editor, '/admin/admin_scribes/new/')

    with caplog.at_level(logging.INFO):
        page = editor.post('/admin/admin_scribes/new/', data={'csrf_token': token, 'name': 'Bertil'})

    assert page.status_code == 302
    assert rows(database[1], text("SELECT id FROM scribes WHERE name = 'Bertil'")) == [(2,)]
    assert 'admin: signet created scribes 2' in caplog.text


def test_award_date_is_read_as_typed_and_checked(editor, database):
    token = csrf_token(editor, '/admin/admin_awards/edit/?id=1')
    form = {'csrf_token': token, 'persona': '70', 'type': '1', 'crown': '4', 'event': '1'}

    editor.post('/admin/admin_awards/edit/?id=1', data={**form, 'date': '2021/3/4'})
    assert rows(database[1], select(Award.date).where(Award.id == 1)) == [('2021-03-04',)]

    page = editor.post('/admin/admin_awards/edit/?id=1', data={**form, 'date': '2021-02-30'})
    assert 'Not a date' in page.get_data(as_text=True)
    assert rows(database[1], select(Award.date).where(Award.id == 1)) == [('2021-03-04',)]  # unchanged


def test_reign_end_may_be_left_empty(editor, database):
    token = csrf_token(editor, '/admin/admin_reigns/edit/?id=1')
    reign, = rows(database[1], select(Reign.sov1, Reign.sov2, Reign.begin).where(Reign.id == 1))

    editor.post('/admin/admin_reigns/edit/?id=1',
                data={'csrf_token': token, 'sov1': reign.sov1, 'sov2': reign.sov2 or '', 'begin': reign.begin, 'end': ''})

    assert rows(database[1], select(Reign.end).where(Reign.id == 1)) == [(None,)]


def test_persona_with_a_new_title(editor, database):
    token = csrf_token(editor, '/admin/admin_personae/edit/?id=80')

    page = editor.post('/admin/admin_personae/edit/?id=80', data={
        'csrf_token': token, 'name': 'Aelfric', 'search_name': 'Aelfric', 'person': '8', 'official': '1',
        'pronouns': '', 'titles-0-title': 'Lord', 'titles-0-main': 'y', 'titles-0-display_title': 'y',
    })

    assert page.status_code == 302
    assert rows(database[1], select(Title.id, Title.title, Title.main).where(Title.persona_id == 80)) == [(3, 'Lord', True)]


def test_failed_save_writes_nothing(editor, database):
    token = csrf_token(editor, '/admin/admin_personae/new/')

    # The database refuses the title, so the persona saved with it must not stay either.
    with Session(database[1]) as session:
        session.execute(text('CREATE TRIGGER refuse BEFORE INSERT ON titles BEGIN SELECT RAISE(ABORT, "no"); END'))
        session.commit()
    editor.post('/admin/admin_personae/new/', data={
        'csrf_token': token, 'name': 'Half Saved', 'person': '9', 'official': '0', 'titles-0-title': 'Lady',
    })

    assert rows(database[1], select(Persona.id).where(Persona.name == 'Half Saved')) == []


def test_delete(editor, database, caplog):
    token = csrf_token(editor, '/admin/admin_awards/')

    with caplog.at_level(logging.INFO):
        editor.post('/admin/admin_awards/delete/', data={'csrf_token': token, 'id': '3'})

    assert rows(database[1], select(Award.id).order_by(Award.id)) == [(1,), (2,)]
    assert 'admin: signet deleted awards 3' in caplog.text


def test_public_pages_stay_read_only(app, database):
    # The admin writes through its own engine; the app's own is still read-only.
    with app.app_context():
        from dw_op.db import get_engine
        with get_engine().connect() as conn, pytest.raises(Exception, match='readonly|read-only|query_only'):
            conn.execute(text("UPDATE people SET notes = 'x' WHERE id = 7"))
    assert rows(database[1], select(Person.notes).where(Person.id == 7)) != [('x',)]
