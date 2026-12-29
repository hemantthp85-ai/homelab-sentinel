$env:LLM_BASE_URL = "http://localhost:1235/v1"
$env:LLM_API_KEY  = "lm-studio"
$env:LLM_MODEL    = "qwen2.5-7b-instruct"
python -m agent.client $args
