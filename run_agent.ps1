$env:LLM_BASE_URL = "http://127.0.0.1:1235/v1"
$env:LLM_API_KEY  = "lm-studio"
$env:LLM_MODEL    = "qwen2.5-7b-instruct-1m"
$env:NO_PROXY     = "localhost,127.0.0.1"
python -m agent.client $args
