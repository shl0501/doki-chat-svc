import time

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.support.paths import REPO_ROOT
from tests.test_fresh_migration_path import fresh_database  # noqa: F401

pytestmark = pytest.mark.pg


@pytest.mark.parametrize('base,target,table,column', [
    ('0018_accepted_attempt_index', '0019_capacity_accounting', 'lifecycle_commands', 'capacity_reservation_id'),
    ('0019_capacity_accounting', '0020_assessment_counters', 'assessment_admission_credits', 'accounted'),
])
def test_legacy_writer_bounds_upgrade_wait_and_rolls_back(fresh_database, base, target, table, column):
    config = Config(str(REPO_ROOT / 'alembic.ini'))
    command.upgrade(config, base)
    with fresh_database.begin() as writer:
        writer.exec_driver_sql(f'LOCK TABLE runtime.{table} IN ROW EXCLUSIVE MODE')
        started = time.monotonic()
        with pytest.raises(sa.exc.DBAPIError) as error:
            command.upgrade(config, target)
        assert getattr(error.value.orig, 'sqlstate', None) == '55P03'
        assert time.monotonic() - started < 2.5
        assert writer.scalar(sa.text('SELECT version_num FROM alembic_version')) == base
        assert column not in {c['name'] for c in sa.inspect(writer).get_columns(table, schema='runtime')}
    command.upgrade(config, target)
    with fresh_database.connect() as conn:
        assert conn.scalar(sa.text('SELECT version_num FROM alembic_version')) == target
        assert column in {c['name'] for c in sa.inspect(conn).get_columns(table, schema='runtime')}
