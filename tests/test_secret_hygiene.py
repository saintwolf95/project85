"""Regresiones contra secretos en la documentación versionada."""
import re
from pathlib import Path
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL_WITH_CREDENTIALS = re.compile(
    r"(?:postgres(?:ql)?|mysql|mssql|mongodb)(?:\+\w+)?://[^\s:/@]+:[^\s@]{3,}@",
    re.IGNORECASE,
)


class SecretHygieneTests(TestCase):
    def test_sqlserver_sync_document_never_contains_database_credentials(self):
        document = ROOT / "docs" / "SQLSERVER_SUPABASE_SYNC.md"
        self.assertFalse(
            DATABASE_URL_WITH_CREDENTIALS.search(document.read_text(encoding="utf-8")),
            "La documentación debe referirse a variables de entorno, no a URLs con credenciales.",
        )
