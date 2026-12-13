from fastapi import APIRouter, Query
from typing import List, Optional
import requests
import logging
from pydantic import BaseModel

router = APIRouter()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("hn")

# Pydantic models
class HackerNewsItemRecord(BaseModel):
    id: Optional[int]
    title: Optional[str]
    by: Optional[str]
    url: Optional[str]
    time: Optional[int]
    score: Optional[int]
    type: Optional[str]
    descendants: Optional[int]
    kids: Optional[List[int]]
    text: Optional[str]

 
TOP_STORIES_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{}.json"

#TODO: method annotations
@router.get("/hackernewstopstories")
def hacker_news_top_stories(search: Optional[str] = Query(None)):
    #TODO: Get IDs of top stories
    ids = requests.get(TOP_STORIES_URL).json()[:50]

    stories = []
    #TODO: Iterate through each ID and check if it contains the "search" terms
    for item_id in ids:
        item = requests.get(ITEM_URL.format(item_id)).json()
        if item is None:
            continue
        # (4.3) filtro pelo título
        if search and search.lower() not in (item.get("title") or "").lower():
            continue
        stories.append(item)

    return stories
