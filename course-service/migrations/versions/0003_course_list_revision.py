import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "course_list_revision",
        sa.Column("singleton", sa.Boolean(), primary_key=True),
        sa.Column("version", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "singleton", name="ck_course_list_revision_singleton"),
    )
    op.execute("INSERT INTO course_list_revision VALUES (true, gen_random_uuid())")
    op.execute("""
        CREATE FUNCTION bump_course_list_revision() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            EXECUTE format(
                'UPDATE %I.course_list_revision SET version = gen_random_uuid() WHERE singleton',
                TG_TABLE_SCHEMA
            );
            RETURN NULL;
        END;
        $$
        """)
    for table in ("courses", "enrollments"):
        op.execute(f"""
            CREATE TRIGGER bump_course_list_revision
            AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION bump_course_list_revision()
            """)


def downgrade():
    for table in ("courses", "enrollments"):
        op.execute(f"DROP TRIGGER bump_course_list_revision ON {table}")
    op.execute("DROP FUNCTION bump_course_list_revision()")
    op.drop_table("course_list_revision")
