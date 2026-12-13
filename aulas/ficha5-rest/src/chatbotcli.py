import json
import sys
import requests


response = requests.post(
  url="https://openrouter.ai/api/v1/chat/completions",
  headers={
    "Authorization": "Bearer <YOUR_API_KEY>",
    "Content-Type": "application/json",
  },
  data=json.dumps({
    "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
    "messages": [
        {
            "role": "system",
            "content": "You are a summarizaer agent. YOu receive a set of search parameters and searcj results and provide a concise summary of the results. Your response must be written in European Portuguese. Your response must be concise and informative."
        },
        {
          "role": "user",
          "content": "Search parameters: 'universidade coimbra'\nsearch results: 'Universidade de Coimbra - Wikipedia\nThe University of Coimbra (UC; Portuguese: Universidade de Coimbra) is a public university in Coimbra, Portugal. Founded in 1290 in Lisbon, it is the oldest university in Portugal and one of the oldest universities in continuous operation in the world. It is the largest university in Portugal by number of students and has a strong reputation for research and teaching excellence. The university has a rich history and has played a significant role in the development of Portuguese culture and society. It is also known for its beautiful campus, which includes several historic buildings and landmarks.'"
}
      ],
    "reasoning": {"enabled": True},
    "temperature": 0
  })
)

response = response.json()
print(response)
response = response
