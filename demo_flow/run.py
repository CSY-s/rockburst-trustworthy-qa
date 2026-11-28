"""Run from the repository root: python -m demo_flow.run."""
import uvicorn

if __name__ == '__main__':
    uvicorn.run('demo_flow.app:app', host='127.0.0.1', port=8770)
