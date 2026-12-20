"""Kiểm tra cấu hình và nơi lưu model."""

from pathlib import Path

from videoocr.config import (
    APP_ROOT,
    DEFAULT_ZH_PROMPT,
    Settings,
    default_model_dir,
    resolve_model_dir,
)


class TestDefaultModelDir:
    def test_sits_next_to_the_app(self):
        assert default_model_dir() == APP_ROOT / "models"

    def test_named_models(self):
        assert default_model_dir().name == "models"


class TestResolveModelDir:
    def test_empty_falls_back_to_default(self):
        assert resolve_model_dir("") == str(default_model_dir())

    def test_none_falls_back_to_default(self):
        assert resolve_model_dir(None) == str(default_model_dir())

    def test_whitespace_falls_back_to_default(self):
        assert resolve_model_dir("   ") == str(default_model_dir())

    def test_explicit_path_is_kept(self, tmp_path):
        assert resolve_model_dir(str(tmp_path)) == str(tmp_path)

    def test_expands_home_shortcut(self):
        resolved = resolve_model_dir("~/models")
        assert "~" not in resolved
        assert resolved.endswith("models")

    def test_strips_surrounding_spaces(self, tmp_path):
        assert resolve_model_dir(f"  {tmp_path}  ") == str(tmp_path)


class TestSettingsRoundTrip:
    def test_saves_and_loads_model_dir(self, tmp_path):
        target = tmp_path / "settings.json"
        Settings(model_dir=r"D:\whisper-models").save(target)
        assert Settings.load(target).model_dir == r"D:\whisper-models"

    def test_missing_file_gives_defaults(self, tmp_path):
        loaded = Settings.load(tmp_path / "chua-co.json")
        assert loaded.model == "large-v3"
        assert loaded.language == "zh"
        assert loaded.model_dir == ""

    def test_corrupt_file_gives_defaults(self, tmp_path):
        target = tmp_path / "settings.json"
        target.write_text("{ hỏng", encoding="utf-8")
        assert Settings.load(target).model == "large-v3"

    def test_unknown_keys_are_ignored(self, tmp_path):
        target = tmp_path / "settings.json"
        target.write_text('{"model": "medium", "khong_biet": 1}', encoding="utf-8")
        assert Settings.load(target).model == "medium"

    def test_round_trip_keeps_every_field(self, tmp_path):
        target = tmp_path / "settings.json"
        original = Settings(
            input_dir=r"D:\Phim", language="en", model="medium",
            chinese_variant="t", batch_size=4, model_dir=r"E:\models",
        )
        original.save(target)
        assert Settings.load(target) == original

    def test_old_default_batch_is_upgraded(self, tmp_path):
        # Cấu hình lưu từ bản cũ, còn đúng mặc định 40 dòng.
        target = tmp_path / "settings.json"
        target.write_text('{"translate_batch_size": 40}', encoding="utf-8")
        assert Settings.load(target).translate_batch_size == 200

    def test_custom_batch_is_kept(self, tmp_path):
        # Người dùng tự chỉnh thì không được tự ý đổi.
        target = tmp_path / "settings.json"
        target.write_text('{"translate_batch_size": 80}', encoding="utf-8")
        assert Settings.load(target).translate_batch_size == 80

    def test_new_settings_are_not_migrated_again(self, tmp_path):
        # Cấu hình mới mà người dùng chủ động đặt 40 thì phải giữ nguyên 40.
        target = tmp_path / "settings.json"
        Settings(translate_batch_size=40).save(target)
        assert Settings.load(target).translate_batch_size == 40

    def test_default_batch_is_200(self):
        assert Settings().translate_batch_size == 200

    def test_default_prompt_is_mandarin(self):
        assert Settings().initial_prompt == DEFAULT_ZH_PROMPT

    def test_save_survives_unwritable_path(self, tmp_path):
        # Không ghi được cấu hình thì cũng không được làm hỏng cả lần chạy.
        Settings().save(Path(tmp_path / "khong-ton-tai") / "a" / "b" / "\0bad.json")


class TestDocumentDefaults:
    def test_documents_default_to_vietnamese_with_summary(self):
        settings = Settings()
        assert settings.doc_language == "vi"
        assert settings.doc_summary is True
        assert settings.mode == "srt"

    def test_old_settings_with_panel_flags_still_load(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text('{"panel_options_open": false, "language": "en"}', encoding="utf-8")
        assert Settings.load(path).language == "en"


class TestAiProvider:
    def test_gemini_stays_default_and_lm_studio_address_is_ready(self):
        settings = Settings()
        assert settings.ai_provider == "gemini"
        assert settings.local_url == "http://localhost:1234/v1"
        assert settings.local_model == ""

    def test_old_settings_without_provider_keep_gemini(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text('{"gemini_model": "gemini-2.5-pro"}', encoding="utf-8")
        assert Settings.load(path).ai_provider == "gemini"
