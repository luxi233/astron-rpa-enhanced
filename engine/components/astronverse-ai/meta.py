import json
import pathlib

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.actionlib.locale import apply_locale, load_locale
from astronverse.actionlib.tree import treeMg
from astronverse.ai.agent import Agent
from astronverse.ai.agent_brain_ext import AgentBrainExt
from astronverse.ai.ai_ops import AIOps
from astronverse.ai.chat import ChatAI
from astronverse.ai.contract import ContractAI
from astronverse.ai.document import DocumentAI
from astronverse.ai.document_image_ext import DocumentWriteExt, ImageAiExt
from astronverse.ai.humanizer_zh_ext import HumanizerZhExt
from astronverse.ai.offline_nlp import OfflineNLP
from astronverse.ai.recruit import RecruitAI
from astronverse.ai.screen_agent import ScreenAgent
from astronverse.ai.semantic import SemanticAI
from astronverse.ai.speech_ext import SpeechExt
from astronverse.ai.voice_tts import VoiceAssistant
from astronverse.baseline.config.config import load_config

LANGS = ("zh_CN", "en_US")

if __name__ == "__main__":
    version = load_config("pyproject.toml")["project"]["version"]
    config.set_config_file("config.yaml")
    atomicMg.register(ChatAI, version=version)
    atomicMg.register(DocumentAI, version=version)
    atomicMg.register(Agent, version=version)
    atomicMg.register(RecruitAI, version=version)
    atomicMg.register(ContractAI, version=version)
    atomicMg.register(SemanticAI, version=version)
    atomicMg.register(ScreenAgent, version=version)
    atomicMg.register(AIOps, version=version)
    atomicMg.register(VoiceAssistant, version=version)
    atomicMg.register(OfflineNLP, version=version)
    atomicMg.register(SpeechExt, version=version)
    atomicMg.register(AgentBrainExt, version=version)
    atomicMg.register(DocumentWriteExt, version=version)
    atomicMg.register(ImageAiExt, version=version)
    atomicMg.register(HumanizerZhExt, version=version)
    atomicMg.meta("meta.json")

    base_meta: dict = json.loads(pathlib.Path("meta.json").read_text(encoding="utf-8"))
    for lang in LANGS:
        locale = load_locale(lang)
        out_dir = pathlib.Path("resources") / lang
        out_dir.mkdir(parents=True, exist_ok=True)

        # meta.json
        meta_path = out_dir / "meta.json"
        meta_path.write_text(
            json.dumps(apply_locale(base_meta, locale), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        treeMg.root_nodes = {}
        treeMg.load_default_node_config(locale=lang)
        treeMg.build_from_meta_and_config(str(meta_path), "config.yaml")
        tree_path = out_dir / "tree.json"
        treeMg.meta(str(tree_path))
