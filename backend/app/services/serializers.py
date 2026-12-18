from app.models import Business
from app.schemas.business import BusinessOut
from app.services import qr, storage


def business_out(b: Business) -> BusinessOut:
    out = BusinessOut.model_validate(b)
    out.logo_url = storage.public_url(b.logo_path)
    out.card_image_url = storage.public_url(b.card_image_path)
    out.registration_url = qr.registration_url(b.slug)
    return out
