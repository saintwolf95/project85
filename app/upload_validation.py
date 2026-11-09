"""Validación de contenido para documentos que se procesan en memoria."""
import io
import zipfile

from fastapi import HTTPException


MAX_DOCX_UNCOMPRESSED_BYTES = 10 * 1_048_576


def validate_reference_upload(filename: str, content: bytes) -> None:
    extension = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if extension in {"txt", "csv"}:
        if b"\x00" in content:
            raise HTTPException(status_code=400, detail="El archivo de texto contiene datos binarios no permitidos.")
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise HTTPException(status_code=400, detail="El archivo debe estar codificado en UTF-8.") from error
        return
    if extension == "pdf":
        if not content.startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail="El contenido no corresponde a un PDF válido.")
        return
    if extension == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = set(archive.namelist())
                uncompressed_size = sum(item.file_size for item in archive.infolist())
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise ValueError("No es un contenedor DOCX")
                if uncompressed_size > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError("DOCX descomprimido demasiado grande")
        except (zipfile.BadZipFile, ValueError) as error:
            raise HTTPException(status_code=400, detail="El contenido no corresponde a un DOCX válido.") from error
