from pathlib import Path
from alembic import op

revision = "lab_001"
down_revision = None


def upgrade():
    op.get_bind().exec_driver_sql(Path(__file__).with_suffix(".sql").read_text())


def downgrade():
    raise RuntimeError("含作业数据的数据库请通过备份恢复，禁止隐式删表")
