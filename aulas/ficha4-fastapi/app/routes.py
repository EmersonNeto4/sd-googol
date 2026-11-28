from fastapi import APIRouter, Request, Form, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from datetime import datetime
from app.models import Project, Employee, Counter

router = APIRouter()

# Create Jinja2 template instances for two template directories.
templates = Jinja2Templates(directory="app/templates")
servlet_templates = Jinja2Templates(directory="app/servlet_templates")

# In-memory list to store projects.
project_list = []

# Utilizadores válidos (só para o exercício)
USERS = {"aluno": "1234", "admin": "admin"}

# "Segurança": dependência que bloqueia quem não tem login
def require_login(request: Request):
    if not request.session.get("logged_in"):
        # 303 + Location -> o browser é redirecionado para /login
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return request.session.get("username")

@router.get("/", response_class=HTMLResponse)
async def root():
    return RedirectResponse(url="/greeting")

@router.get("/greeting", response_class=HTMLResponse)
async def greeting(request: Request, name: str = "World"):
    return templates.TemplateResponse("greeting.html", {
        "request": request,
        "name": name,
        "othername": "SD"
    })

@router.get("/givemeatable", response_class=HTMLResponse)
async def give_me_a_table(request: Request):
    employees = [
        Employee(id=1, name="José", telephone="9199999", salary=1890),
        Employee(id=2, name="Marisa", telephone="9488444", salary=2120),
        Employee(id=3, name="Hélio", telephone="93434444", salary=2500),
    ]
    return templates.TemplateResponse("table.html", {"request": request, "emp": employees})

@router.get("/projects", response_class=HTMLResponse)
async def list_projects(request: Request, user: str = Depends(require_login)):
    return templates.TemplateResponse("projects.html", {"request": request, "projects": project_list})

@router.get("/create-project", response_class=HTMLResponse)
async def create_project_form(request: Request, user: str = Depends(require_login)):
    # Pass an empty project object to the template.
    return templates.TemplateResponse("create-project.html", {"request": request, "project": {}})

@router.post("/save-project", response_class=HTMLResponse)
async def save_project_submission(
    request: Request, 
    user: str = Depends(require_login),
    id: int = Form(None),
    title: str = Form(...),
    type: str = Form(...),
    color: str = Form(""),
    description: str = Form(""),
    days: int = Form(0),
    price: float = Form(0.0),
    featured: bool = Form(False),
    launchDate: str = Form(None)
):
    # TODO create a new Project and add it to the projects list
    project = Project(
        id=id,
        title=title,
        type=type,
        color=color,
        description=description,
        days=days,
        price=price,
        featured=featured,
        launchDate=launchDate,
    )
    project_list.append(project)

    
    return templates.TemplateResponse("result.html", {"request": request, "project": project})

@router.get("/counters", response_class=HTMLResponse)
async def counters(request: Request):
    # Manual session counter stored under key "counter"
    session = request.session
    counter_manual = session.get("counter", 0) + 1
    session["counter"] = counter_manual

    # Request-scoped counter: a new Counter instance per request.
    request_counter = Counter().next()

    # Session-scoped counter simulation: stored under key "nSession2"
    session_counter2 = session.get("nSession2", 0) + 1
    session["nSession2"] = session_counter2

    # Application-scoped counter: stored globally in app state.
    application_counter: Counter = request.app.state.application_counter
    application_counter_value = application_counter.next()

    return templates.TemplateResponse("counter.html", {
        "request": request,
        "sessioncounter": counter_manual,
        "requestcounter2": request_counter,
        "sessioncounter2": session_counter2,
        "applicationcounter2": application_counter_value
    })

# Simulated servlet: returns a simple "Hello World!" HTML snippet.
@router.get("/exampleServlet/AnnotationExample", response_class=HTMLResponse)
async def example_servlet(request: Request):
    html_content = "<p>Hello World!</p>"
    return HTMLResponse(content=html_content)

# Simulated ThymeleafServlet endpoints using Jinja2.
@router.get("/thymeleafServlet/hellofromservlet.html", response_class=HTMLResponse)
async def thymeleaf_hellofromservlet(request: Request):
    return servlet_templates.TemplateResponse("hellofromservlet.html", {
        "request": request,
        "name": "friendly student!!!!!",
        "thename": "Jonas",
        "completeurl": "http://localhost:8080/thymeleafServlet/hellofromservlet.html"
    })

@router.get("/thymeleafServlet/urls.html", response_class=HTMLResponse)
async def thymeleaf_urls(request: Request):
    return servlet_templates.TemplateResponse("urls.html", {
        "request": request,
        "name": "friendly student!!!!!",
        "thename": "Jonas",
        "completeurl": "http://localhost:8080/thymeleafServlet/urls.html"
    })

@router.get("/session-demo", response_class=HTMLResponse)
async def session_demo(request: Request):
    session = request.session

    session["username"] = "aluno"                         # str
    session["visits"] = session.get("visits", 0) + 1      # int
    session["favorites"] = ["FastAPI", "Spring"]          # list
    session["last_project"] = Project(title="Teste", type="web").dict()  # objeto -> dict

    # Voltar a transformar o dict em objeto Project
    project = Project(**session["last_project"])

    items = [(k, v, type(v).__name__) for k, v in session.items()]
    return templates.TemplateResponse("session.html", {
        "request": request,
        "items": items,
        "project": project,
    })

@router.get("/session-clear", response_class=HTMLResponse)
async def session_clear(request: Request):
    request.session.clear()
    return RedirectResponse(url="/session-demo")

@router.get("/login", response_class=HTMLResponse)
async def login_form(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": None})

@router.post("/login", response_class=HTMLResponse)
async def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    if USERS.get(username) == password:
        request.session["logged_in"] = True
        request.session["username"] = username
        return RedirectResponse(url="/projects", status_code=303)
    return templates.TemplateResponse("login.html", {"request": request, "error": "Credenciais inválidas"})

@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)
