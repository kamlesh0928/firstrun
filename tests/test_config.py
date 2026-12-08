import pytest

from firstrun.config import Config, load_config
from firstrun.errors import ConfigError


def write(tmp_path, body: str):
    path = tmp_path / "firstrun.toml"
    path.write_text(body)
    return path


class TestLoading:
    def test_no_path_gives_defaults(self):
        assert load_config(None) == Config()

    def test_missing_default_file_is_fine(self, tmp_path):
        assert load_config(tmp_path / "firstrun.toml") == Config()

    def test_missing_explicit_file_is_an_error(self, tmp_path):
        with pytest.raises(ConfigError, match="not found"):
            load_config(tmp_path / "typo.toml", required=True)

    def test_full_example(self, tmp_path):
        config = load_config(
            write(
                tmp_path,
                """
                [firstrun]
                timeout = 180
                long_running_timeout = 20
                skip = ["npm run deploy"]
                sections = ["Installation"]

                pass_env = ["NPM_CONFIG_REGISTRY"]

                [firstrun.env]
                DATABASE_URL = "sqlite:///test.db"

                [firstrun.steps."npm start"]
                timeout = 30
                """,
            )
        )
        assert config.timeout == 180
        assert config.long_running_timeout == 20
        assert config.skip == ("npm run deploy",)
        assert config.sections == ("Installation",)
        assert config.env == {"DATABASE_URL": "sqlite:///test.db"}
        assert config.pass_env == ("NPM_CONFIG_REGISTRY",)
        assert config.step_timeouts == {"npm start": 30}


class TestValidation:
    @pytest.mark.parametrize(
        ("body", "message"),
        [
            ("[firstrun]\nwat = 3", "Unknown \\[firstrun\\] key"),
            ("[other]\nx = 1", "Unknown top-level"),
            ("[firstrun]\ntimeout = 'x'", "positive integer"),
            ("[firstrun]\ntimeout = true", "positive integer"),
            ("[firstrun]\ntimeout = 0", "positive integer"),
            ("[firstrun]\nskip = 'x'", "list of strings"),
            ("[firstrun]\nskip = [1]", "list of strings"),
            ("[firstrun.env]\nBAD-NAME = 'x'", "invalid variable name"),
            ("[firstrun.env]\nA = 1", "must be a string"),
            ("[firstrun]\npass_env = ['not valid']", "invalid variable name"),
            ("[firstrun.steps.'x']\nretries = 2", "only contain"),
            ("[firstrun.steps.'x']\ntimeout = -1", "positive integer"),
            ("not valid toml [", "Could not read"),
        ],
    )
    def test_invalid_config_gives_a_clear_error(self, tmp_path, body, message):
        with pytest.raises(ConfigError, match=message):
            load_config(write(tmp_path, body))


class TestSkip:
    def test_matches_substrings(self):
        config = Config(skip=("deploy",))
        assert config.should_skip("npm run deploy:prod")
        assert not config.should_skip("npm run build")
