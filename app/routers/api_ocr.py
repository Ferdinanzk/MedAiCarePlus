import asyncio
from fastapi import APIRouter, UploadFile, File, Depends
from fastapi.responses import JSONResponse
from app.dependencies import get_consented_user
from app.services.ocr_service import OCRService, OCRServiceError, read_image

router = APIRouter(prefix="/api/ocr", tags=["ocr-api"])


@router.post("/parse")
async def parse_prescription(
    file: UploadFile = File(...),
    user: dict = Depends(get_consented_user),
):
    """Upload a prescription image and return structured OCR results."""
    image_bytes = await file.read()
    svc = OCRService.get_instance()
    try:
        result = await read_image(svc, image_bytes)
    except asyncio.TimeoutError:
        return JSONResponse(
            {"error": "OCR exceeded its time limit. Please retry.", "code": "ocr_provider_timeout"},
            status_code=504,
        )
    except OCRServiceError as exc:
        return JSONResponse({"error": exc.message, "code": exc.code}, status_code=exc.status_code)
    if "error" in result:
        return JSONResponse({"error": result["error"], "code": "ocr_failed"}, status_code=503)
    return result
