"""
API REST para a biblioteca de ebooks do Alfredo Reads.

Endpoints:
    POST   /api/library/books          — Upload de PDF/EPUB
    GET    /api/library/books           — Lista/busca livros
    GET    /api/library/books/{id}      — Detalhes + capítulos
    DELETE /api/library/books/{id}      — Remove livro e arquivos
    POST   /api/library/books/{id}/play — Inicia leitura em um cômodo
    POST   /api/library/books/{id}/pause  — Pausa leitura
    POST   /api/library/books/{id}/resume — Retoma leitura
"""
import asyncio
import json
import logging
import os
import shutil
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.brain.memory import models
from core.brain.memory.database import get_db, SessionLocal

logger = logging.getLogger("alfredo.library")

router = APIRouter(prefix="/api/library", tags=["Library"])

# Diretório base para armazenamento de ebooks
LIBRARY_DIR = os.path.join(os.getcwd(), "data", "library")
UPLOAD_DIR = os.path.join(LIBRARY_DIR, "uploads")

# Conjunto de capítulos atualmente sendo processados (para evitar duplicatas)
_processing_chapters: set[tuple[int, int]] = set()
_processing_lock = asyncio.Lock()


# ── Schemas Pydantic ─────────────────────────────────────────────────────────

class VoiceSelectionRequest(BaseModel):
    voice_name: str

class PlayRequest(BaseModel):
    room_id: str
    chapter_index: int = 0

class RoomRequest(BaseModel):
    room_id: str


# ── Upload ───────────────────────────────────────────────────────────────────

@router.post("/books")
async def upload_book(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Upload de PDF/EPUB. Extrai texto e metadados, cria Book + BookChapters."""
    if not file.filename:
        raise HTTPException(400, "Arquivo sem nome")

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in (".pdf", ".epub"):
        raise HTTPException(400, f"Formato não suportado: {ext}. Use .pdf ou .epub.")

    # Salva o arquivo em disco
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    upload_path = os.path.join(UPLOAD_DIR, file.filename)
    content = await file.read()
    with open(upload_path, "wb") as f:
        f.write(content)

    logger.info("Arquivo recebido: %s (%d bytes)", file.filename, len(content))

    try:
        from core.brain.reading.extractor import extract_book, save_chapters_to_disk

        metadata = extract_book(upload_path)

        # Cria o registro do livro
        book = models.Book(
            title=metadata.title,
            author=metadata.author,
            source_filename=file.filename,
            format=ext.lstrip("."),
            total_chapters=len(metadata.chapters),
        )
        db.add(book)
        db.flush()  # Gera o ID

        # Salva texto dos capítulos em disco
        text_paths = save_chapters_to_disk(book.id, metadata.chapters, LIBRARY_DIR)

        # Cria registros dos capítulos
        for ch, text_path in zip(metadata.chapters, text_paths):
            chapter = models.BookChapter(
                book_id=book.id,
                index=ch.index,
                title=ch.title,
                raw_text_path=text_path,
            )
            db.add(chapter)

        db.commit()
        db.refresh(book)

        logger.info("Livro criado: id=%d, '%s', %d capítulos", book.id, book.title, book.total_chapters)

        return {
            "id": book.id,
            "title": book.title,
            "author": book.author,
            "format": book.format,
            "total_chapters": book.total_chapters,
            "source_filename": book.source_filename,
        }

    except Exception as e:
        logger.error("Erro ao processar upload: %s", e)
        # Limpa arquivo em caso de erro
        if os.path.exists(upload_path):
            os.remove(upload_path)
        raise HTTPException(500, f"Erro ao processar ebook: {e}")


# ── Listagem e Busca ─────────────────────────────────────────────────────────

@router.get("/books")
def list_books(q: Optional[str] = None, db: Session = Depends(get_db)):
    """Lista livros da biblioteca, com busca opcional por título/autor."""
    query = db.query(models.Book).order_by(models.Book.added_at.desc())
    if q:
        search = f"%{q}%"
        query = query.filter(
            models.Book.title.ilike(search) | models.Book.author.ilike(search)
        )
    books = query.all()
    return [
        {
            "id": b.id,
            "title": b.title,
            "author": b.author,
            "added_at": b.added_at.isoformat() if b.added_at else None,
            "source_filename": b.source_filename,
            "format": b.format,
            "total_chapters": b.total_chapters,
            "cover_path": b.cover_path,
        }
        for b in books
    ]


@router.get("/books/{book_id}")
def get_book(book_id: int, db: Session = Depends(get_db)):
    """Detalhes de um livro + lista de capítulos com status."""
    book = db.query(models.Book).filter(models.Book.id == book_id).first()
    if not book:
        raise HTTPException(404, "Livro não encontrado")

    chapters = (
        db.query(models.BookChapter)
        .filter(models.BookChapter.book_id == book_id)
        .order_by(models.BookChapter.index)
        .all()
    )

    return {
        "id": book.id,
        "title": book.title,
        "author": book.author,
        "added_at": book.added_at.isoformat() if book.added_at else None,
        "source_filename": book.source_filename,
        "format": book.format,
        "total_chapters": book.total_chapters,
        "cover_path": book.cover_path,
        "chapters": [
            {
                "id": ch.id,
                "book_id": ch.book_id,
                "index": ch.index,
                "title": ch.title,
                "has_annotation": ch.annotation_json is not None,
                "has_audio": ch.audio_path is not None,
            }
            for ch in chapters
        ],
    }


# ── Remoção ──────────────────────────────────────────────────────────────────

@router.delete("/books/{book_id}")
def delete_book(book_id: int, db: Session = Depends(get_db)):
    """Remove livro, capítulos, e todos os arquivos associados."""
    book = db.query(models.Book).filter(models.Book.id == book_id).first()
    if not book:
        raise HTTPException(404, "Livro não encontrado")

    # Remove arquivos do disco
    book_dir = os.path.join(LIBRARY_DIR, str(book_id))
    if os.path.exists(book_dir):
        shutil.rmtree(book_dir, ignore_errors=True)

    # Remove do banco (cascade deleta capítulos)
    db.delete(book)
    db.commit()

    logger.info("Livro removido: id=%d, '%s'", book_id, book.title)
    return {"status": "deleted"}


# ── Reprodução ───────────────────────────────────────────────────────────────

@router.post("/books/{book_id}/play")
async def play_book(book_id: int, req: PlayRequest, db: Session = Depends(get_db)):
    """Inicia a leitura de um capítulo em um cômodo.

    Para reprodução LOCAL (navegador): retorna audio_url — o GET /audio
    bloqueia até o capítulo estar pronto (o navegador mostra "carregando").

    Para reprodução em SATÉLITE: prepara o capítulo e transmite em background.
    Retorna imediatamente para evitar timeout do frontend (15s).
    """
    book = db.query(models.Book).filter(models.Book.id == book_id).first()
    if not book:
        raise HTTPException(404, "Livro não encontrado")

    chapter = (
        db.query(models.BookChapter)
        .filter(
            models.BookChapter.book_id == book_id,
            models.BookChapter.index == req.chapter_index,
        )
        .first()
    )
    if not chapter:
        raise HTTPException(404, f"Capítulo {req.chapter_index} não encontrado")

    if req.room_id != "local":
        # Satellite: prepara e transmite em background — retorna já
        _update_session(db, req.room_id, book_id, req.chapter_index, "playing")
        asyncio.create_task(_prepare_and_stream(req.room_id, chapter, db))
    # Para local: o GET /audio cuida da preparação quando o navegador solicitar

    # Pré-processa o próximo capítulo em background
    next_index = req.chapter_index + 1
    if next_index < book.total_chapters:
        asyncio.create_task(_preprocess_next_chapter(book_id, next_index))

    return {
        "status": "playing",
        "book_id": book_id,
        "chapter_index": req.chapter_index,
        "chapter_title": chapter.title,
        "audio_url": f"/api/library/books/{book_id}/chapters/{req.chapter_index}/audio" if req.room_id == "local" else None
    }


@router.get("/voices")
def get_voices():
    """Retorna a lista de vozes disponíveis no Edge TTS (Português)."""
    return {
        "voices": [
            {"id": "pt-BR-FranciscaNeural", "name": "Francisca (Feminino, Padrão)"},
            {"id": "pt-BR-AntonioNeural", "name": "Antonio (Masculino)"},
            {"id": "pt-BR-ThalitaNeural", "name": "Thalita (Feminino)"},
            {"id": "pt-PT-DuarteNeural", "name": "Duarte (Portugal, Masculino)"},
            {"id": "pt-PT-RaquelNeural", "name": "Raquel (Portugal, Feminino)"}
        ]
    }

@router.patch("/books/{book_id}/voice")
def update_book_voice(book_id: int, req: VoiceSelectionRequest, db: Session = Depends(get_db)):
    """Atualiza a voz selecionada para ler o livro."""
    book = db.query(models.Book).filter(models.Book.id == book_id).first()
    if not book:
        raise HTTPException(404, "Livro não encontrado")
    
    book.voice_name = req.voice_name
    db.commit()
    return {"status": "ok", "voice_name": book.voice_name}

@router.get("/books/{book_id}/chapters/{chapter_index}/audio")
async def get_chapter_audio(book_id: int, chapter_index: int, db: Session = Depends(get_db)):
    """Retorna o arquivo de áudio do capítulo para reprodução local no navegador.
    Se o áudio ainda não existir, bloqueia a requisição até ser gerado."""
    chapter = (
        db.query(models.BookChapter)
        .filter(
            models.BookChapter.book_id == book_id,
            models.BookChapter.index == chapter_index,
        )
        .first()
    )
    if not chapter:
        raise HTTPException(404, "Capítulo não encontrado")
    
    # Gera o áudio se não existir. Como isso é um GET bloqueante, 
    # o navegador vai achar que o MP3 está apenas "carregando"
    audio_path = await _ensure_chapter_ready(chapter, db)

    if not os.path.exists(audio_path):
        raise HTTPException(404, "Arquivo de áudio não encontrado no disco")
        
    return FileResponse(audio_path, media_type="audio/mpeg")


@router.post("/books/{book_id}/pause")
async def pause_book(book_id: int, req: RoomRequest, db: Session = Depends(get_db)):
    """Pausa a leitura no cômodo."""
    session = (
        db.query(models.SessionState)
        .filter(models.SessionState.room_id == req.room_id)
        .first()
    )
    if session and session.skill_name == "manage_book_reading":
        state = json.loads(session.state_data) if session.state_data else {}
        state["status"] = "paused"
        session.state_data = json.dumps(state)
        db.commit()

    # Enviar comando de parar áudio para o satélite sem bloquear o endpoint
    asyncio.create_task(_send_stop_to_satellite(req.room_id))

    return {"status": "paused"}


@router.post("/books/{book_id}/resume")
async def resume_book(book_id: int, req: RoomRequest, db: Session = Depends(get_db)):
    """Retoma a leitura de onde parou."""
    session = (
        db.query(models.SessionState)
        .filter(models.SessionState.room_id == req.room_id)
        .first()
    )
    if not session or session.skill_name != "manage_book_reading":
        raise HTTPException(400, "Nenhuma leitura ativa neste cômodo")

    state = json.loads(session.state_data) if session.state_data else {}
    chapter_index = state.get("chapter_index", 0)

    chapter = (
        db.query(models.BookChapter)
        .filter(
            models.BookChapter.book_id == book_id,
            models.BookChapter.index == chapter_index,
        )
        .first()
    )
    if not chapter:
        raise HTTPException(404, f"Capítulo {chapter_index} não encontrado")

    audio_path = await _ensure_chapter_ready(chapter, db)
    state["status"] = "playing"
    session.state_data = json.dumps(state)
    db.commit()

    asyncio.create_task(_stream_audio_to_satellite(req.room_id, audio_path, db))

    return {"status": "playing", "chapter_index": chapter_index}


# ── Helpers internos ─────────────────────────────────────────────────────────

async def _ensure_chapter_ready(chapter: models.BookChapter, db: Session) -> str:
    """Garante que o capítulo está anotado e sintetizado. Retorna o audio_path.

    A anotação via Gemini é síncrona e bloqueante — executamos em thread separada
    para não travar o event loop. Cada etapa tem timeout individual.

    Usa um lock em memória para evitar que duas tasks preparem o MESMO capítulo
    simultaneamente (quando o usuário clica play várias vezes).
    """
    from core.brain.reading.annotator import annotate_chapter, segments_to_json, segments_from_json
    from core.brain.reading.synthesizer import synthesize_chapter

    ch_key = (chapter.book_id, chapter.index)

    # Se o áudio já existe, retorna imediatamente (cache)
    if chapter.audio_path and os.path.exists(chapter.audio_path):
        return chapter.audio_path

    # Lock para evitar processamento duplicado do mesmo capítulo
    async with _processing_lock:
        if ch_key in _processing_chapters:
            # Outra task já está processando este capítulo — aguarda
            logger.info("Capítulo %d do livro %d já está sendo processado por outra task — aguardando", ch_key[1], ch_key[0])
            # Aguarda até 5 minutos pelo outro processo terminar
            deadline = time.time() + 300
            while time.time() < deadline:
                await asyncio.sleep(2)
                if chapter.audio_path and os.path.exists(chapter.audio_path):
                    return chapter.audio_path
                # Recarrega do banco para verificar se outro processo salvou
                db.refresh(chapter)
                if chapter.audio_path and os.path.exists(chapter.audio_path):
                    return chapter.audio_path
            logger.warning("Timeout aguardando processamento concorrente do capítulo %d", ch_key[1])
        _processing_chapters.add(ch_key)

    try:
        # 1. Anotação (se necessário)
        if chapter.annotation_json is None:
            text_path = os.path.join(LIBRARY_DIR, chapter.raw_text_path) if chapter.raw_text_path else None
            if text_path and os.path.exists(text_path):
                with open(text_path, "r", encoding="utf-8") as f:
                    chapter_text = f.read()
            else:
                logger.warning("Texto do capítulo %d não encontrado", chapter.index)
                chapter_text = "(Texto não disponível)"

            logger.info("Anotando capítulo %d do livro %d...", chapter.index, chapter.book_id)

            # annotate_chapter() faz chamada síncrona ao Gemini — roda em thread
            # para não bloquear o event loop. Timeout de 120s.
            segments = await asyncio.wait_for(
                asyncio.to_thread(annotate_chapter, chapter_text),
                timeout=120.0,
            )
            chapter.annotation_json = segments_to_json(segments)
            db.commit()
        else:
            segments = segments_from_json(chapter.annotation_json)

        # 2. Síntese (se necessário)
        if not chapter.audio_path or not os.path.exists(chapter.audio_path):
            logger.info("Sintetizando capítulo %d do livro %d...", chapter.index, chapter.book_id)
            voice_name = chapter.book.voice_name if chapter.book else "pt-BR-FranciscaNeural"
            audio_path = await asyncio.wait_for(
                synthesize_chapter(chapter.book_id, chapter.index, segments, voice_name),
                timeout=600.0,  # 10 minutos para síntese completa
            )
            chapter.audio_path = audio_path
            db.commit()
        else:
            audio_path = chapter.audio_path

        return audio_path
    finally:
        _processing_chapters.discard(ch_key)


async def _preprocess_next_chapter(book_id: int, chapter_index: int):
    """Pré-processa o próximo capítulo em background (anotação + síntese)."""
    db = SessionLocal()
    try:
        chapter = (
            db.query(models.BookChapter)
            .filter(
                models.BookChapter.book_id == book_id,
                models.BookChapter.index == chapter_index,
            )
            .first()
        )
        if chapter and chapter.audio_path is None:
            logger.info("Pré-processando capítulo %d do livro %d em background...", chapter_index, book_id)
            await _ensure_chapter_ready(chapter, db)
    except Exception as e:
        logger.error("Erro no pré-processamento do capítulo %d: %s", chapter_index, e)
    finally:
        db.close()


async def _prepare_and_stream(room_id: str, chapter, db_orig: Session):
    """Prepara capítulo (anotação + síntese) e envia para o satélite, tudo em background.

    Usa sessão própria do banco para evitar uso da sessão da requisição original
    após o retorno da resposta HTTP.
    """
    from core.brain.memory.database import SessionLocal

    db = SessionLocal()
    try:
        # Recarrega o capítulo na nova sessão
        chapter = db.query(models.BookChapter).filter(models.BookChapter.id == chapter.id).first()
        if not chapter:
            logger.error("Capítulo %d não encontrado ao preparar streaming", getattr(chapter, "index", "?"))
            return

        audio_path = await asyncio.wait_for(
            _ensure_chapter_ready(chapter, db),
            timeout=600.0,
        )
        await asyncio.wait_for(
            _stream_audio_to_satellite(room_id, audio_path, db),
            timeout=600.0,
        )
    except asyncio.TimeoutError:
        logger.error("Timeout ao preparar/transmitir capítulo para room_id=%s", room_id)
    except Exception as e:
        logger.error("Erro no _prepare_and_stream: %s", e)
    finally:
        db.close()


async def _stream_audio_to_satellite(room_id: str, audio_path: str, db: Session):
    """Envia o arquivo de áudio para o satélite do cômodo via WebSocket.

    Inclui timeout por chunk para evitar travar se o WebSocket cair.
    """
    from core.api.satellite import manager

    # Encontra o device_id ativo neste room
    device = db.query(models.Device).filter(models.Device.room_id == room_id).first()
    if not device:
        logger.warning("Nenhum device encontrado para room_id=%s", room_id)
        return

    ws = manager.active_satellites.get(device.device_id)
    if not ws:
        logger.warning("Satélite %s não está online", device.device_id)
        return

    try:
        if not os.path.exists(audio_path):
            logger.error("Arquivo de áudio não encontrado: %s", audio_path)
            return

        file_size = os.path.getsize(audio_path)
        logger.info("Streaming %d bytes para %s (%s)...", file_size, device.device_id, room_id)

        # Lê e envia em chunks de 8KB (mesmo padrão do TTS streaming)
        total_sent = 0
        import time
        t_start = time.time()

        with open(audio_path, "rb") as f:
            while True:
                chunk = f.read(8192)
                if not chunk:
                    break
                # Timeout por chunk: se o WebSocket caiu, não trava para sempre
                await asyncio.wait_for(ws.send_bytes(chunk), timeout=30.0)
                total_sent += len(chunk)

        # Calcula delay (48kbps = 6000 bytes/s)
        expected_duration = total_sent / 6000.0
        elapsed = time.time() - t_start
        delay = expected_duration - elapsed + 0.5

        if delay > 0:
            logger.info(
                "[BOOK AUDIO] bytes=%d, dur=%.1fs, delay=%.1fs",
                total_sent, expected_duration, delay,
            )
            await asyncio.sleep(delay)

        # Sinaliza fim do áudio
        await ws.send_text(json.dumps({"type": "tts_end"}))
        logger.info("Áudio do livro enviado com sucesso para %s", device.device_id)

    except asyncio.TimeoutError:
        logger.error("Timeout ao enviar chunk para %s — satélite pode estar offline", device.device_id)
    except Exception as e:
        logger.error("Erro ao enviar áudio para %s: %s", device.device_id, e)


async def _send_stop_to_satellite(room_id: str):
    """Envia comando de parar áudio para o satélite."""
    from core.api.satellite import manager

    db = SessionLocal()
    try:
        device = db.query(models.Device).filter(models.Device.room_id == room_id).first()
        if device:
            await manager.send_command_to_satellite(device.device_id, "tts_end")
    except Exception as e:
        logger.error("Erro ao enviar stop para %s: %s", room_id, e)
    finally:
        db.close()


def _update_session(db: Session, room_id: str, book_id: int, chapter_index: int, status: str):
    """Cria ou atualiza o SessionState para a leitura do livro."""
    from datetime import datetime, timezone

    existing = (
        db.query(models.SessionState)
        .filter(models.SessionState.room_id == room_id)
        .first()
    )

    state_data = json.dumps({
        "book_id": book_id,
        "chapter_index": chapter_index,
        "status": status,
    })

    if existing:
        existing.skill_name = "manage_book_reading"
        existing.state_data = state_data
        existing.updated_at = datetime.now(timezone.utc)
    else:
        new_session = models.SessionState(
            room_id=room_id,
            skill_name="manage_book_reading",
            state_data=state_data,
        )
        db.add(new_session)

    db.commit()
