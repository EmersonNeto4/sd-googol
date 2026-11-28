import requests
import json

class SinglePrompt:

  # Ollama endpoint - Generate API
  url = "http://localhost:11434/api/generate"
  
  def main(self):

    try:
        prompt = input("You: ")

        generate_payload = {
            "model": "gemma3:270m",
            "prompt": prompt,
            "stream": False
        }

        # Send POST request
        response = requests.post(self.url, json=generate_payload)

        # Parse and print response
        if response.status_code == 200:
            result = response.json()
            print("Gemma3 (270m): " + result.get("response", "No response field found."))
        else:
            print(f"Error {response.status_code}: {response.text}")
            
    except KeyboardInterrupt:
        print("\nExiting...")

if __name__ == "__main__":
  SinglePrompt().main()
