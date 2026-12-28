# Deploy in about 15 minutes

1. **GitHub.** Create an empty public repository called `clean-deed`. In this folder, run:
   ```bash
   git init -b main
   git add .
   git commit -m "CleanDeed: messy property data to one trusted record per house"
   git remote add origin https://github.com/YOUR-USERNAME/clean-deed.git
   git push -u origin main
   ```
2. **Vercel.** Sign up at vercel.com with GitHub. Choose **Add New > Project**, import `clean-deed` and press **Deploy**. No settings are needed.
3. The page now says "No database connected". That is expected.
4. **Database.** In the Vercel project, open **Storage**, create a **Neon** Postgres database on the free plan, and connect it to the project. This adds `DATABASE_URL` for you. Choose the region closest to the one your Vercel functions use.
5. **Redeploy.** Open **Deployments**, then the menu on the latest one, then **Redeploy**.
6. **AI helper (optional).** Under **Environment Variables**, add `GEMINI_API_KEY` or `ANTHROPIC_API_KEY`, then redeploy. Never commit a key.
7. **Check it** in a private browser window and on your phone:
   - Load Week 1. You should see 187 rows, 120 houses and 5 held.
   - Load Week 2 and decide one conflict.
   - Refresh, redeploy once more, and confirm your decision is still there.
   - If visitors are asked to log in to Vercel, turn off **Deployment Protection** in the project settings, or share the production domain.

If a page shows an error, open **Logs** in Vercel and copy the last lines.
