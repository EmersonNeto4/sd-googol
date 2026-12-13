from chat_app.routes import router
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

app = FastAPI()
# Include our routes (all endpoints are in chat_app/routes.py)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)

app.mount("/", StaticFiles(directory="chat_app/static", html=True), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("chat_app.main:app", host="0.0.0.0", port=8080, reload=True)
