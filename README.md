# PyClass – Python Learning Platform

**PyClass** is a web-based learning platform designed to support students in learning Python programming through an accessible and structured learning environment.

The project focuses on building a practical educational web application, combining backend development, database integration, and web application deployment.

## Overview

Learning programming requires more than just reading theoretical materials. Students need an environment where learning resources and supporting tools can be organized and accessed conveniently.

PyClass aims to address this need by providing a centralized platform for Python learning.

## Key Objectives

- Build a web application that supports Python learning.
- Organize learning-related content in a structured environment.
- Develop backend functionality using Python and Flask.
- Integrate persistent data storage.
- Deploy and maintain a web application in a production-like environment.

## Tech Stack

| Category | Technology |
|---|---|
| Backend | Python, Flask |
| Frontend | HTML, CSS, JavaScript |
| Database | PostgreSQL |
| Deployment | Render |
| Version Control | Git, GitHub |

## Architecture

PyClass follows a client-server architecture.

```text
+----------------------+
|    Client Browser    |
+----------------------+
           |
           | HTTP Requests
           v
+----------------------+
|     Flask Server     |
|                      |
|  Routing & Business  |
|       Logic          |
+----------------------+
           |
           | Database Queries
           v
+----------------------+
|     PostgreSQL       |
|                      |
|   Persistent Data    |
+----------------------+
```

### Main Components

- **Frontend:** Provides the user interface and handles user interactions.
- **Backend:** Processes HTTP requests, implements application logic, and communicates with the database.
- **Database:** Stores application data persistently.

## Getting Started

### Prerequisites

- Python 3.10+
- pip
- Git
- PostgreSQL

### 1. Clone the repository

```bash
git clone https://github.com/LeoWestSide/PyClass.git

cd PyClass
```

### 2. Create a virtual environment

```bash
python -m venv venv
```

Activate it:

**Windows**

```bash
venv\Scripts\activate
```

**macOS / Linux**

```bash
source venv/bin/activate
```

### 3. Install dependencies

Install the packages specified by the project's dependency configuration.

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Configure the database connection and other required application settings through environment variables.

Do not commit credentials or sensitive configuration values to version control.

### 5. Run the application

For the Flask application entry point:

```bash
python app.py
```

For a Gunicorn-based deployment:

```bash
gunicorn app:app
```

> The commands above assume the application entry point is `app.py` and the Flask instance is named `app`. Adjust them if the source structure differs.

## Deployment

The project has been deployed using [Render](https://render.com/).

Deployment URL: [PyClass – Live Application](https://pyclass-lcn5.onrender.com/)

The deployment demonstrates the process of running a Python web application in a cloud hosting environment.

## Engineering Focus

Through this project, the development work focuses on:

- Building server-side functionality with Flask.
- Understanding client-server communication.
- Integrating a relational database.
- Managing application configuration.
- Deploying a Python web application.
- Troubleshooting application runtime and deployment issues.

## Future Improvements

- Improve the learning experience and content organization.
- Expand learning and practice features.
- Improve input validation and error handling.
- Add automated testing.
- Strengthen application security and deployment configuration.

## Author

**Ngo Tran Ngan Do**

GitHub: [LeoWestSide](https://github.com/LeoWestSide)

---

*PyClass is an educational software project developed to explore Python backend development and practical web application engineering.*
