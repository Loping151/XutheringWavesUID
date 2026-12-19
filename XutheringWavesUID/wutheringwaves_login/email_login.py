from core_kuro.api import config, email_login_entry as email_login_entry
from ..utils.database.models import WavesLangSettings

config.language = WavesLangSettings
