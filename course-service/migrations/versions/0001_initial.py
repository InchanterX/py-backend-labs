from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE courses (
        teacher_id UUID NOT NULL,
        title VARCHAR(255) NOT NULL,
        description TEXT,
        status VARCHAR(16) NOT NULL,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_course_status CHECK (status IN ('DRAFT','ACTIVE','CLOSED')),
        CONSTRAINT ck_course_title CHECK (length(title) BETWEEN 15 AND 255),
        CONSTRAINT ck_course_description CHECK (description IS NULL OR length(description)
        BETWEEN 32 AND 4096)
        )
    """)
    op.execute("""
        CREATE INDEX ix_course_listing ON courses (created_at, id)
    """)
    op.execute("""
        CREATE INDEX ix_courses_teacher_id ON courses (teacher_id)
    """)
    op.execute("""
        CREATE TABLE idempotency (
        actor_id UUID NOT NULL,
        method VARCHAR(16) NOT NULL,
        path VARCHAR(512) NOT NULL,
        key UUID NOT NULL,
        request_hash VARCHAR(64) NOT NULL,
        response_status INTEGER NOT NULL,
        response_body JSONB NOT NULL,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT uq_idempotency UNIQUE (actor_id, method, path, key),
        CONSTRAINT ck_idempotency_success CHECK (response_status BETWEEN 200 AND 299)
        )
    """)
    op.execute("""
        CREATE TABLE inbox (
        payload_hash VARCHAR(64) NOT NULL,
        processed_at TIMESTAMP WITH TIME ZONE NOT NULL,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id)
        )
    """)
    op.execute("""
        CREATE TABLE outbox (
        aggregate_id UUID NOT NULL,
        event_type VARCHAR(64) NOT NULL,
        payload JSONB NOT NULL,
        attempts INTEGER NOT NULL,
        next_attempt_at TIMESTAMP WITH TIME ZONE NOT NULL,
        published_at TIMESTAMP WITH TIME ZONE,
        lease_until TIMESTAMP WITH TIME ZONE,
        lease_token UUID,
        last_error VARCHAR(128),
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_outbox_attempts CHECK (attempts >= 0),
        CONSTRAINT ck_outbox_lease CHECK ((lease_until IS NULL) = (lease_token IS NULL))
        )
    """)
    op.execute("""
        CREATE INDEX ix_outbox_due ON outbox (next_attempt_at, created_at) WHERE
        published_at IS NULL
    """)
    op.execute("""
        CREATE TABLE assignments (
        course_id UUID NOT NULL,
        title TEXT NOT NULL,
        description TEXT,
        submit_limit INTEGER NOT NULL,
        date_start DATE NOT NULL,
        date_end DATE NOT NULL,
        materials_url TEXT,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_assignment_dates CHECK (date_end >= date_start),
        CONSTRAINT ck_assignment_limit CHECK (submit_limit BETWEEN 3 AND 10),
        CONSTRAINT ck_assignment_title CHECK (length(title) >= 1),
        FOREIGN KEY(course_id) REFERENCES courses (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_assignment_listing ON assignments (course_id, created_at, id)
    """)
    op.execute("""
        CREATE INDEX ix_assignments_course_id ON assignments (course_id)
    """)
    op.execute("""
        CREATE TABLE enrollments (
        course_id UUID NOT NULL,
        student_id UUID NOT NULL,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT uq_enrollment UNIQUE (course_id, student_id),
        FOREIGN KEY(course_id) REFERENCES courses (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_enrollment_listing ON enrollments (course_id, created_at,
        student_id)
    """)
    op.execute("""
        CREATE INDEX ix_enrollments_course_id ON enrollments (course_id)
    """)
    op.execute("""
        CREATE INDEX ix_enrollments_student_id ON enrollments (student_id)
    """)
    op.execute("""
        CREATE TABLE similarities (
        assignment_id UUID NOT NULL,
        status VARCHAR(16) NOT NULL,
        result JSONB,
        artifacts_url TEXT,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_similarity_status CHECK (status IN
        ('PENDING','PROCESSING','COMPLETED','FAILED')),
        FOREIGN KEY(assignment_id) REFERENCES assignments (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_similarities_assignment_id ON similarities (assignment_id)
    """)
    op.execute("""
        CREATE INDEX ix_similarity_listing ON similarities (assignment_id, created_at, id)
    """)
    op.execute("""
        CREATE TABLE submissions (
        assignment_id UUID NOT NULL,
        student_id UUID NOT NULL,
        attempt_no INTEGER NOT NULL,
        repository_url TEXT NOT NULL,
        submitted_at TIMESTAMP WITH TIME ZONE NOT NULL,
        status VARCHAR(16) NOT NULL,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT uq_submission_attempt UNIQUE (assignment_id, student_id, attempt_no),
        CONSTRAINT ck_submission_attempt CHECK (attempt_no >= 1),
        CONSTRAINT ck_submission_status CHECK (status IN
        ('SUBMITTED','PROCESSING','COMPLETED','FAILED')),
        FOREIGN KEY(assignment_id) REFERENCES assignments (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_submission_listing ON submissions (assignment_id, student_id,
        submitted_at, id)
    """)
    op.execute("""
        CREATE INDEX ix_submissions_assignment_id ON submissions (assignment_id)
    """)
    op.execute("""
        CREATE INDEX ix_submissions_student_id ON submissions (student_id)
    """)
    op.execute("""
        CREATE TABLE reviews (
        submission_id UUID NOT NULL,
        author_id UUID NOT NULL,
        feedback TEXT NOT NULL,
        mark FLOAT NOT NULL,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_review_mark CHECK (mark BETWEEN 10 AND 100),
        FOREIGN KEY(submission_id) REFERENCES submissions (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_review_listing ON reviews (submission_id, created_at, id)
    """)
    op.execute("""
        CREATE INDEX ix_reviews_submission_id ON reviews (submission_id)
    """)
    op.execute("""
        CREATE TABLE snapshots (
        submission_id UUID NOT NULL,
        storage_url TEXT NOT NULL,
        commit_sha TEXT NOT NULL,
        checksum TEXT NOT NULL,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT uq_snapshot_submission UNIQUE (id, submission_id),
        UNIQUE (submission_id),
        FOREIGN KEY(submission_id) REFERENCES submissions (id)
        )
    """)
    op.execute("""
        CREATE TABLE checks (
        submission_id UUID NOT NULL,
        snapshot_id UUID,
        status VARCHAR(16) NOT NULL,
        result JSONB,
        artifacts_url TEXT,
        id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT fk_check_snapshot FOREIGN KEY(snapshot_id, submission_id) REFERENCES
        snapshots (id, submission_id),
        CONSTRAINT ck_check_status CHECK (status IN
        ('PENDING','PROCESSING','COMPLETED','FAILED')),
        FOREIGN KEY(submission_id) REFERENCES submissions (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_check_listing ON checks (submission_id, created_at, id)
    """)
    op.execute("""
        CREATE INDEX ix_checks_submission_id ON checks (submission_id)
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_check_active ON checks (submission_id) WHERE status IN
        ('PENDING','PROCESSING')
    """)
    op.execute("""
        CREATE TABLE similarity_run_snapshots (
        similarity_run_id UUID NOT NULL,
        snapshot_id UUID NOT NULL,
        position INTEGER NOT NULL,
        PRIMARY KEY (similarity_run_id, snapshot_id),
        CONSTRAINT uq_similarity_position UNIQUE (similarity_run_id, position),
        FOREIGN KEY(similarity_run_id) REFERENCES similarities (id) ON DELETE CASCADE,
        FOREIGN KEY(snapshot_id) REFERENCES snapshots (id)
        )
    """)


def downgrade():
    op.execute('DROP TABLE "similarity_run_snapshots"')
    op.execute('DROP TABLE "checks"')
    op.execute('DROP TABLE "snapshots"')
    op.execute('DROP TABLE "reviews"')
    op.execute('DROP TABLE "submissions"')
    op.execute('DROP TABLE "similarities"')
    op.execute('DROP TABLE "enrollments"')
    op.execute('DROP TABLE "assignments"')
    op.execute('DROP TABLE "outbox"')
    op.execute('DROP TABLE "inbox"')
    op.execute('DROP TABLE "idempotency"')
    op.execute('DROP TABLE "courses"')
