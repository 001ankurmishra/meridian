# ruff: noqa: E501
"""Constrain policy writes to synthetic document ingestion."""

import os

from alembic import op

revision = "b709c1202213"
down_revision = "b709c1202212"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute(f"REVOKE INSERT ON documents, document_chunks FROM {role}")
    op.execute("""
        CREATE FUNCTION public.ingest_synthetic_policy(
            id uuid, title text, version text, source text, chunks jsonb
        ) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
            SET search_path=pg_catalog,public AS $$
        BEGIN
            IF length(title) NOT BETWEEN 1 AND 200 OR length(source) NOT BETWEEN 1 AND 250
               OR jsonb_array_length(chunks) NOT BETWEEN 1 AND 400 THEN
                RAISE EXCEPTION 'Invalid policy metadata';
            END IF;
            INSERT INTO public.documents(document_id,title,document_type,version,
                source_url_or_ref,is_synthetic)
            VALUES (id,title,'internal_policy',version,source,true);
            INSERT INTO public.document_chunks(chunk_id,document_id,chunk_text,chunk_index,embedding)
            SELECT gen_random_uuid(),id,item->>'content',ordinal-1,
                CAST(item->>'embedding' AS public.vector(384))
            FROM jsonb_array_elements(chunks) WITH ORDINALITY AS c(item,ordinal);
        END $$;
        REVOKE ALL ON FUNCTION public.ingest_synthetic_policy(uuid,text,text,text,jsonb) FROM PUBLIC;
    """)
    op.execute(
        f"GRANT EXECUTE ON FUNCTION public.ingest_synthetic_policy(uuid,text,text,text,jsonb) TO {role}"
    )


def downgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote_identifier(
        os.environ.get("APP_DB_USER", "meridian_app")
    )
    op.execute(
        "DROP FUNCTION public.ingest_synthetic_policy(uuid,text,text,text,jsonb)"
    )
    op.execute(f"GRANT INSERT ON documents, document_chunks TO {role}")
