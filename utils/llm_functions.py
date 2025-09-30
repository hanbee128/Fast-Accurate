from openai import OpenAI
import os
import json
import requests
import warnings
import numpy as np
import asyncio
import aiohttp

warnings.filterwarnings('ignore')

def get_session_completion(chat_history, model="gpt-4o", max_tokens=4095,
                           temperature=0.7, logprobs=True, top_logprobs=None):
    # config.json 파일 경로를 동적으로 찾기
    current_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(os.path.dirname(current_dir), "config.json")
    with open(config_path, "r") as f:
        config = json.load(f)
    
    # Check if using local model (Ollama)
    if model.startswith("llama") or model.startswith("qwen") or model.startswith("mixtral"):
        return get_ollama_completion(chat_history, model, max_tokens, temperature, logprobs, top_logprobs)
    
    # OpenAI API
    api_key = config["OPENAI_API_KEY"]

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }

    def fetch_completion(messages):
        resp = requests.post("https://api.openai.com/v1/chat/completions", headers=headers,
                             json={
                                 "model": model,
                                 "messages": messages,
                                 "max_tokens": max_tokens,
                                 "temperature": temperature,
                                 "logprobs": logprobs,
                                 "top_logprobs": top_logprobs,
                             })

        return resp.json()

    result = fetch_completion(chat_history)

    if result['choices'][0]['finish_reason'] == 'length':
        chat_history.append({
            "role": "assistant",
            "content": result["choices"][0]['message']["content"]
        })
        chat_history.append({
            "role": "user",
            "content": f'''Continue.'''
        })
        next_result = fetch_completion(chat_history)

        result["choices"][0]['message']["content"] += "\n"
        result["choices"][0]['logprobs']["content"].append({'token': '\n', 'logprob': -3.0e-05, 'bytes': [10], 'top_logprobs': []})
        result["choices"][0]['message']["content"] += next_result["choices"][0]['message']["content"]
        result["choices"][0]['logprobs']["content"] += next_result["choices"][0]['logprobs']["content"]

    return result


def get_ollama_completion(chat_history, model, max_tokens=4095, temperature=0.7, logprobs=True, top_logprobs=None):
    """
    Ollama API를 사용하여 로컬 모델과 통신하는 함수
    """
    # config.json 파일 경로를 동적으로 찾기
    current_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(os.path.dirname(current_dir), "config.json")
    with open(config_path, "r") as f:
        config = json.load(f)
    
    # Ollama 서버 설정 (기본값: localhost:11434)
    ollama_url = config.get("OLLAMA_URL", "http://localhost:11434")
    
    # 모델명 매핑 (사용자가 간단한 이름을 사용할 수 있도록)
    model_mapping = {
        "llama3.1:8b": "llama3.1:8b",
        "llama3.1:70b": "llama3.1:70b", 
        "qwen2.5:72b": "qwen2.5:72b",
        "mixtral:8x22b": "mixtral:8x22b"
    }
    
    ollama_model = model_mapping.get(model, model)
    
    headers = {
        "Content-Type": "application/json"
    }
    
    def fetch_ollama_completion(messages):
        payload = {
            "model": ollama_model,
            "messages": messages,
            "stream": False,  # 스트리밍 비활성화
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            }
        }
        
        # Ollama는 logprobs를 직접 지원하지 않으므로 간단한 구조로 응답 생성
        resp = requests.post(f"{ollama_url}/api/chat", headers=headers, json=payload)
        
        if resp.status_code != 200:
            raise Exception(f"Ollama API error: {resp.status_code} - {resp.text}")
        
        try:
            result = resp.json()
        except json.JSONDecodeError as e:
            print(f"JSON decode error: {e}")
            print(f"Response text: {resp.text}")
            raise Exception(f"Failed to parse Ollama response: {e}")
        
        # OpenAI 형식으로 변환
        openai_format = {
            "choices": [{
                "message": {
                    "content": result.get("message", {}).get("content", ""),
                    "role": "assistant"
                },
                "finish_reason": "stop",
                "logprobs": {
                    "content": []  # Ollama는 logprobs를 지원하지 않음
                }
            }]
        }
        
        return openai_format
    
    result = fetch_ollama_completion(chat_history)
    
    # 길이 제한으로 인한 연속 생성은 Ollama에서는 다르게 처리
    if result['choices'][0]['finish_reason'] == 'length':
        chat_history.append({
            "role": "assistant", 
            "content": result["choices"][0]['message']["content"]
        })
        chat_history.append({
            "role": "user",
            "content": "Continue."
        })
        next_result = fetch_ollama_completion(chat_history)
        
        result["choices"][0]['message']["content"] += "\n" + next_result["choices"][0]['message']["content"]
    
    return result


def seq_prob(completion):
    if 'choices' not in completion:
        print("Invalid response structure:", json.dumps(completion, indent=2))
        raise KeyError("The completion response does not contain 'choices' key")
    
    response_text = completion["choices"][0]['message']["content"].strip()
    logprobs_content = completion["choices"][0]['logprobs']['content']
    
    # Ollama의 경우 logprobs가 비어있으므로 균등한 확률로 처리
    if not logprobs_content:
        # PDDL 액션 라인들을 추출하고 균등한 확률 할당
        lines = response_text.split('\n')
        action_lines = []
        
        for line in lines:
            line = line.strip()
            if not line or line.startswith(';'):
                continue
            action_lines.append(line)
        
        # 각 액션에 균등한 확률 할당 (1.0 / 액션 수)
        uniform_prob = 1.0 / len(action_lines) if action_lines else 1.0
        action_probabilities = [uniform_prob] * len(action_lines)
        
        actions_with_probabilities = list(zip(action_lines, action_probabilities))
        return actions_with_probabilities
    
    # OpenAI API의 경우 기존 로직 사용
    token_logprobs = [token['logprob'] for token in logprobs_content]
    tokens = [token['token'] for token in logprobs_content]

    action_logprobs = []
    current_action_logprob = 0
    action_lines = []

    # Split response text into lines
    lines = response_text.split('\n')

    # Filter out comment lines and collect non-comment lines
    for line in lines:
        line = line.strip()
        if not line or line.startswith(';'):
            continue
        action_lines.append(line)

    # Process tokens to calculate action log probabilities
    action_idx = 0
    for token, logprob in zip(tokens, token_logprobs):
        if token.endswith(',') or token.endswith('\n'):
            current_action_logprob += logprob
            if action_idx < len(action_lines):
                action_logprobs.append(current_action_logprob)
                current_action_logprob = 0
                action_idx += 1
        else:
            current_action_logprob += logprob
    if current_action_logprob != 0 and action_idx < len(action_lines):
        action_logprobs.append(current_action_logprob)

    action_probabilities = [np.exp(logprob) for logprob in action_logprobs]

    # Ensure we do not exceed the number of actions found
    if len(action_probabilities) > len(action_lines):
        action_probabilities = action_probabilities[:len(action_lines)]

    actions_with_probabilities = list(zip(action_lines, action_probabilities))

    return actions_with_probabilities
