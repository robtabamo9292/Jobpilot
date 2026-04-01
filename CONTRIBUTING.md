# Contributing to JobPilot

Thanks for your interest in contributing! Here's how to get started.

## Development Setup

```bash
# Clone the repo
git clone https://github.com/robtabamo9292/jobpilot.git
cd jobpilot

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Run
python jobpilot.py
```

## How to Contribute

### Reporting Bugs
Open an issue with:
- What you expected to happen
- What actually happened
- Steps to reproduce
- Your OS and Python version

### Suggesting Features
Open an issue with the `enhancement` label. Describe the feature and why it would be useful.

### Submitting Code

1. Fork the repository
2. Create a feature branch: `git checkout -b feature/your-feature`
3. Make your changes
4. Test locally — make sure the app runs and the web UI works
5. Commit with a clear message: `git commit -m "Add email notifications for new jobs"`
6. Push: `git push origin feature/your-feature`
7. Open a Pull Request

### Code Style
- Keep it simple — this is a single-file application by design
- Use type hints where it helps readability
- Follow PEP 8 conventions
- Test your changes with both Ollama active and inactive (keyword fallback)

## Areas Where Help Is Needed

- Additional job board support (Glassdoor, ZipRecruiter, Google Jobs)
- Email/Slack notifications when new jobs are found
- Docker container for easy deployment
- Resume parsing and auto-tailoring
- Test coverage
- Documentation improvements

## Code of Conduct

Be respectful. Be constructive. We're all here to make job searching less painful.
