"""Editing the Order of Precedence, with Flask-Admin, at /admin.

It is off unless ADMIN_USERS names the accounts (from USERS) that may
use it. They log in as usual, at /login; DISABLE_AUTH does not open it.
Its pages write through their own engine, so the rest of the app stays
read-only. In production that can be a database account of its own:
ADMIN_DB_USER and ADMIN_DB_PWD, or ADMIN_DB_URL, replace the DB_*
settings here.

Every change is logged with who made it, what kind of record and its
id, but not what it holds.
"""

import logging
import warnings

from flask import current_app, redirect, request, session, url_for
from flask_admin import Admin, AdminIndexView, expose
from flask_admin.contrib.sqla import ModelView
from flask_admin.contrib.sqla.form import AdminModelConverter
from flask_admin.form import SecureForm
from flask_admin.model.form import converts
from sqlalchemy import event, func, select
from sqlalchemy.orm import scoped_session, sessionmaker
from wtforms import HiddenField, StringField, TextAreaField, ValidationError

from dw_op import models as m
from dw_op.db import create_db_engine

# Text columns long enough to want a text area; other text gets one line.
LONG_TEXT = {'notes', 'blazon', 'emblazon', 'description', 'scroll_comment', 'provenance'}


def may_edit():
    username = session.get('username')
    return (username is not None
            and username in current_app.config['USERS']
            and username in current_app.config.get('ADMIN_USERS', ()))


def to_stored_date(value):
    """A typed date as stored (YYYY-MM-DD); empty becomes None; anything else is kept for the check."""
    if value is None or not value.strip():
        return None
    date = m.parse_typed_date(value)
    return date.isoformat() if date else value.strip()


def valid_date(form, field):
    if field.data is not None and m.parse_date(field.data) is None:
        raise ValidationError('Not a date. Use YYYY-MM-DD, such as 2024-05-01.')


class Converter(AdminModelConverter):
    @converts('Text')
    def conv_Text(self, column, field_args, **extra):
        self._string_common(column=column, field_args=field_args, **extra)
        field = TextAreaField if column.name in LONG_TEXT else StringField
        return field(**field_args)

    @converts('dw_op.models.DateText')
    def conv_DateText(self, column, field_args, **extra):
        self._nullable_common(column, field_args)
        field_args['filters'] = [to_stored_date]
        field_args['validators'].append(valid_date)
        field_args.setdefault('description', 'YYYY-MM-DD')
        return StringField(**field_args)


class EditorView(ModelView):
    form_base_class = SecureForm  # CSRF token on every form
    model_form_converter = Converter
    can_view_details = True
    can_export = False
    page_size = 50

    def is_accessible(self):
        return may_edit()

    def inaccessible_callback(self, name, **kwargs):
        return redirect(url_for('auth.login', next=request.full_path))

    def after_model_change(self, form, model, is_created):
        log('created' if is_created else 'changed', model)

    def after_model_delete(self, model):
        log('deleted', model)


class Home(AdminIndexView):
    @expose('/')
    def index(self):
        if not may_edit():
            return redirect(url_for('auth.login', next=request.full_path))
        return super().index()


def log(action, model):
    current_app.logger.info('admin: %s %s %s %s', session.get('username'), action,
                            type(model).__tablename__, model.id)


#
# The views
#

class PersonaView(EditorView):
    column_list = ['name', 'person', 'official', 'pronouns', 'display_pronouns']
    column_searchable_list = ['name', 'search_name']
    column_filters = ['official']
    column_default_sort = 'name'
    form_columns = ['name', 'search_name', 'person', 'official', 'pronouns', 'display_pronouns']
    form_ajax_refs = {'person': {'fields': ['forename', 'surname', 'first_name', 'last_name']}}
    # The inline form needs the title's id; empty for a new one, which gets one on saving.
    inline_models = [(m.Title, {
        'form_columns': ['id', 'title', 'main', 'display_title'],
        'form_overrides': {'id': HiddenField},
        'form_args': {'id': {'validators': [], 'filters': [lambda value: int(value) if value else None]}},
    })]


class PersonView(EditorView):
    column_list = ['id', 'official_persona', 'forename', 'surname', 'region', 'consent']
    column_labels = {'official_persona': 'Official persona'}
    column_searchable_list = ['forename', 'surname', 'first_name', 'last_name']
    column_filters = ['consent', 'region.name']
    column_default_sort = ('id', True)
    form_excluded_columns = ['personae']


class AwardView(EditorView):
    column_list = ['persona', 'type', 'date', 'crown', 'event', 'scroll_status', 'last_updated']
    column_searchable_list = ['date', 'scroll_comment']
    column_filters = ['type.name', 'crown.name', 'scroll_status.name', 'scribe.name']
    column_default_sort = ('id', True)
    form_columns = ['persona', 'type', 'date', 'crown', 'event',
                    'scribe', 'scroll_status', 'scroll_updated', 'scroll_comment', 'provenance']
    form_ajax_refs = {
        'persona': {'fields': ['name'], 'page_size': 20},
        'event': {'fields': ['name'], 'page_size': 20},
    }


class AwardTypeView(EditorView):
    column_list = ['name', 'group', 'precedence', 'category', 'open', 'repeatable', 'recommendable']
    column_searchable_list = ['name']
    column_filters = ['group.name', 'recommendable', 'open']
    column_default_sort = 'name'


class EventView(EditorView):
    column_list = ['name', 'startdate', 'slug']
    column_searchable_list = ['name', 'slug']
    column_default_sort = ('startdate', True)


class ReignView(EditorView):
    column_list = ['sov1', 'sov2', 'begin', 'end']
    column_labels = {'sov1': 'Sovereign', 'sov2': 'Consort'}
    column_searchable_list = ['sov1', 'sov2']
    column_default_sort = ('begin', True)


class TitleView(EditorView):
    column_list = ['persona', 'title', 'main', 'display_title']
    column_searchable_list = ['title']
    form_ajax_refs = {'persona': {'fields': ['name'], 'page_size': 20}}


class NamedView(EditorView):
    column_searchable_list = ['name']
    column_default_sort = 'name'


VIEWS = [
    (PersonaView, m.Persona, 'Personae', None),
    (PersonView, m.Person, 'People', None),
    (AwardView, m.Award, 'Awards', None),
    (AwardTypeView, m.AwardType, 'Award types', 'Lists'),
    (NamedView, m.Group, 'Groups', 'Lists'),
    (EditorView, m.AwardCategory, 'Award categories', 'Lists'),
    (NamedView, m.Crown, 'Crowns', 'Lists'),
    (EventView, m.Event, 'Events', 'Lists'),
    (ReignView, m.Reign, 'Reigns', 'Lists'),
    (NamedView, m.Region, 'Regions', 'Lists'),
    (NamedView, m.Scribe, 'Scribes', 'Signet'),
    (NamedView, m.ScrollStatus, 'Scroll status', 'Signet'),
    (TitleView, m.Title, 'Titles', None),
]


#
# Sessions and ids
#

def engine_config(config):
    settings = dict(config)
    for key in ('DB_URL', 'DB_USER', 'DB_PWD'):
        if config.get('ADMIN_' + key):
            settings[key] = config['ADMIN_' + key]
    return settings


def assign_ids(session, flush_context, instances):
    """Give new rows an id where the database does not.

    Most tables have no AUTO_INCREMENT: the next id is one more than the
    highest. Two editors adding at the same moment get the same id; the
    second one's save then fails, and nothing is written.
    """
    next_ids = {}
    for obj in session.new:
        pk = obj.__table__.primary_key.columns.values()[0]
        if pk.autoincrement is not False or getattr(obj, pk.key) is not None:
            continue
        if pk.table.name not in next_ids:
            next_ids[pk.table.name] = session.scalar(select(func.coalesce(func.max(pk), 0))) + 1
        setattr(obj, pk.key, next_ids[pk.table.name])
        next_ids[pk.table.name] += 1


def init_app(app):
    """Add /admin, if ADMIN_USERS names anyone."""
    if not app.config.get('ADMIN_USERS'):
        return
    if app.logger.level == logging.NOTSET:
        app.logger.setLevel(logging.INFO)  # so the log of changes shows, not only warnings
    engine = create_db_engine(engine_config(app.config), writable=True)
    factory = sessionmaker(bind=engine)
    event.listen(factory, 'before_flush', assign_ids)
    sessions = scoped_session(factory)

    @app.teardown_appcontext
    def remove_session(exception):
        sessions.remove()

    admin = Admin(app, name='Order of Precedence', index_view=Home(url='/admin'))
    with warnings.catch_warnings():
        # Flask-Admin would rather have a Flask-SQLAlchemy object; a scoped session works the same.
        warnings.simplefilter('ignore', DeprecationWarning)
        for view, model, name, category in VIEWS:
            admin.add_view(view(model, sessions, name=name, category=category,
                                endpoint='admin_' + model.__tablename__))
    app.extensions['dw_op_admin_engine'] = engine
