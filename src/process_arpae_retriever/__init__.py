from dotenv import load_dotenv
load_dotenv()

from .arpae import _ArpaeRetriever
import importlib.util
if importlib.util.find_spec('pygeoapi') is not None:
    from .arpae import ArpaeRetrieverProcessor

from .main import run_arpae_retriever
from .utils.strings import parse_event
