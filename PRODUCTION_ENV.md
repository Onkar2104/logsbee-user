# Production environment

Copy .env.production.example to .env.production privately. The filled file is ignored by Git. Keep local .env unchanged. Render uses its process environment; enter the production values in the Render Environment dashboard (do not upload blank placeholders over existing credentials). Preserve the existing production database URL, JWT secret, OTP hash secret, email credentials and shared reminder token.

The identity Python application currently reads .env and process environment variables, not .env.production automatically. To explicitly launch a local process with the production file, use python-dotenv's CLI if installed, or load the file into the process environment before starting Python. Prefer Render's environment dashboard for production. Never run migrations, tests or workers against production unintentionally.

Set CORS_ORIGINS and SECURITY_ALLOWED_ORIGINS to exact HTTPS frontend origins. Keep managed sessions disabled until the frontend Vercel proxy is configured and tested; activate both frontend and identity flags together. Keep legacy auth enabled until other clients are migrated. See SECURITY_CRON_DEPLOYMENT.md for separate GitHub Actions variables and secrets. Keep production scheduling disabled until approved.

For external email, use the variables in `.env.production.example` with the centralized HTTPS URL and a private key mounted as a restricted file. Configure the independent security CRON through its documented GitHub environment. Keep both processes in internal mode during deployment until the centralized API, worker and service credential are ready.
