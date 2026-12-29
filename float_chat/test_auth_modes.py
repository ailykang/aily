import os, unittest, json
from unittest.mock import patch, Mock
import engine

class AuthModesTests(unittest.TestCase):
    def test_auth_modes_credential_selection_and_no_fallback(self):
        fixture={'OPENAI_API_KEY':'synthetic-openai','ANTHROPIC_API_KEY':'synthetic-claude','GEMINI_API_KEY':'synthetic-google','CLAUDE_CODE_USE_BEDROCK':'1'}
        with patch.dict(os.environ,fixture,clear=True), patch('engine.Path.home',return_value=engine.Path('.')):
            for provider in ('codex','claude','agy'):
                env,flags=engine.cli_auth_plan(provider,'subscription','fixture',check=False)
                self.assertTrue(set(fixture).isdisjoint(env))
            for provider,key in [('codex','CODEX_API_KEY'),('claude','ANTHROPIC_API_KEY')]:
                env,flags=engine.cli_auth_plan(provider,'api','fixture',check=False)
                self.assertIn(key,env)
                self.assertNotIn('GEMINI_API_KEY',env)
                self.assertNotIn('CLAUDE_CODE_USE_BEDROCK',env)
                self.assertNotIn('synthetic-openai',' '.join(flags))
                self.assertNotIn('synthetic-claude',' '.join(flags))
            with self.assertRaises(ValueError):engine.cli_auth_plan('agy','api','fixture',check=False)
        with patch.dict(os.environ,{},clear=True), patch('engine.Path.home',return_value=engine.Path('.')):
            with self.assertRaises(ValueError):engine.cli_auth_plan('claude','api','fixture',check=False)
        with patch('engine.subprocess.run',return_value=Mock(returncode=0,stdout='Logged in using ChatGPT',stderr='')):
            engine.cli_auth_plan('codex','subscription','fixture')
            with self.assertRaises(ValueError):engine.cli_auth_plan('codex','api','fixture')
        with patch('engine.subprocess.run',return_value=Mock(returncode=0,stdout=json.dumps({'loggedIn':True,'authMethod':'api_key','apiProvider':'firstParty'}),stderr='')):
            with self.assertRaises(ValueError):engine.cli_auth_plan('claude','subscription','fixture')
