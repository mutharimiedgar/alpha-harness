# Run Alpha Harness on Railway

This branch (`railway`) adds a password page in front of the app, storage that survives
redeploys, and the Docker build Railway uses. The normal desktop app is unchanged.

## Set it up

The first deployment may fail. That is expected until step 5 is done.

1. **Create the project.** In Railway choose **New Project → Deploy from GitHub repo**. Give
   Railway access to the GitHub account that owns this fork, then pick `alpha-harness`.
2. **Choose the branch.** Service → **Settings → Source**: set the branch to `railway`.
3. **Add storage.** Right-click the service → **Attach volume**. Mount path: `/data`
4. **Add variables.** Service → **Variables**:

   | Name | Value |
   |---|---|
   | `ALPHA_HARNESS_PASSWORD` | A new password of 16 characters or more. Not your BRAIN one. Seal it. |
   | `PORT` | `8080` |

5. **Add the address.** Service → **Settings → Networking → Generate Domain**, port `8080`.
6. **Deploy.** Press **Deploy** on the pending changes, or redeploy the latest one.
7. **Open it.** Go to the Railway address. Enter the server password, then sign in to BRAIN
   inside the app.

`railway.json` sets the rest (health check, one copy, restarts, no sleeping).

## If it does not start

The last line of the deploy log says what is missing:

| Log says | Do this |
|---|---|
| `Set ALPHA_HARNESS_PASSWORD…` | Step 4: the password is missing or too short |
| `This server has no public address yet…` | Step 5, then redeploy |
| `Attach a volume mounted at /data…` | Step 3: the mount path must be `/data` |

A build that does not use the `Dockerfile` is on the wrong branch: step 2.

## Good to know

- Never put the password or any BRAIN login in this repository. It is public.
- Use one server per BRAIN account, and do not run the same account on a PC at the same time:
  both would spend the same simulation quota.
- Never raise the number of replicas above one. The database allows only one.
- To sign every browser out, change `ALPHA_HARNESS_PASSWORD` and redeploy.
- With your own domain, also set `ALPHA_HARNESS_PUBLIC_HOST` to it, such as `alpha.example.com`.
- The volume holds the saved BRAIN login and the key that opens it. Guard its backups.

## Update it later

The Update button does not work here. Sync the fork's `main` on GitHub, merge `main` into
`railway`, and Railway deploys it by itself.
