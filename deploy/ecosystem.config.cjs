module.exports = {
  apps: [
    {
      name: 'ai-pitu',
      cwd: '/home/azureuser/ai-pitu/backend',
      script: '/home/azureuser/ai-pitu/backend/.venv/bin/python',
      args: 'run.py',
      interpreter: 'none',
      instances: 1,
      exec_mode: 'fork',
      autorestart: true,
      watch: false,
      max_memory_restart: '900M',
      env: {
        PYTHONUNBUFFERED: '1',
      },
    },
  ],
};
