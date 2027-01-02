# Hosting AE3GIS for a class

How to run AE3GIS on a server that students reach from their own computers. To try
it on your own machine, `./start.sh` is enough.

## What you need

- A Linux machine with Docker Engine, or a Mac with Docker Desktop.
- Docker Compose 2.24.4 or newer (`docker compose version`).
- Room for the labs: **every student's lab runs on this machine**. Count the nodes
  of your lesson, times the students working at once.

**Who you let in matters.** AE3GIS controls the machine's Docker, and everyone with
an account can open a root shell inside their own lab's containers. Use a machine
that holds nothing else of value, and give accounts only to people you would let use
it.

## Start it

```bash
cp .env.example .env      # then set AE3GIS_ADMIN_PASSWORD in it
chmod 600 .env
./start.sh --prod
```

It builds the images, starts them in the background and waits until they answer.
Open `http://<the server>:3000`, sign in as `admin`, and share the join code from
**Students** with your class.

Compared with a plain `./start.sh`:

- It refuses to start while accounts are off.
- It runs the built images, so editing or pulling the source changes nothing until
  you start it again.
- Only the web app can be reached from other machines. The API's own port answers on
  the server alone.
- It starts again by itself after a reboot, if Docker does.

For the other commands on this page, tell Docker Compose which files to use, once per
terminal:

```bash
export COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
docker compose ps         # both should say "healthy"
docker compose logs -f
docker compose down       # stops AE3GIS; labs and data stay
```

`docker compose down -v` would delete the data as well: every account, topology and
exercise.

## Settings

They go in `.env`; run `./start.sh --prod` again after a change.

| Setting | Default | What it does |
|---|---|---|
| `AE3GIS_PORT` | `3000` | The web app's port |
| `AE3GIS_BIND` | `0.0.0.0` | The address it listens on. `127.0.0.1` when a proxy on this machine is in front |
| `AE3GIS_API_PORT` | `8000` | The API's port, on the server only |
| `AE3GIS_PROXY_HOPS` | `1` | `2` when a proxy is in front (see HTTPS) |
| `AE3GIS_STUDENT_MAX_LABS` | `1` | Labs each student may run at once |
| `AE3GIS_CLASS_PAUSE_MAX_MINUTES` | `60` | A paused class goes on by itself after this |
| `AE3GIS_BACKUP_KEEP` | `14` | Copies of the database to keep of each kind, `0` for none |
| `AE3GIS_DOCKER_SOCKET` | `/var/run/docker.sock` | Docker's socket (see Rootless Docker) |
| `AE3GIS_HOSTNAME` | `ae3gis-backend` | Must differ between two AE3GIS instances on one Docker. Destroy all labs before you change it |
| `AE3GIS_DRIVER_SECURITY_OPT` | `[]` | `["apparmor=unconfined"]` if traffic and link conditions fail on a host with AppArmor |

[`.env.example`](../.env.example) lists the rest, including the AI agent and tutor.

## HTTPS

AE3GIS speaks plain HTTP, so passwords cross the network unencrypted. On any network
you don't trust, put a proxy with a certificate in front. With
[Caddy](https://caddyserver.com) on the same machine, the whole Caddyfile is:

```
ae3gis.example.edu {
    reverse_proxy 127.0.0.1:3000
}
```

and in `.env`:

```bash
AE3GIS_BIND=127.0.0.1     # only through the proxy
AE3GIS_PROXY_HOPS=2       # so failed sign-ins are counted per person
```

With another proxy, make sure it passes WebSockets on (terminals and live views use
them), sets `X-Forwarded-For`, and does not cut off quiet connections.

## Backups

AE3GIS copies its database once a day, and before an update changes it. The database
holds accounts, classes, topologies, tutorials, exercises and everything students
answered.

**Not in these copies:** saved labs, checkpoints and the labs students submitted,
which are images in Docker, and captures and datasets, which are files in the data
volume. To keep those, back up the machine.

The copies are in the same data volume as the database, so they help with a mistake
or a bad update, not with a lost disk. Fetch them to another place now and then. They
contain password hashes: keep them private.

```bash
docker compose exec backend python scripts/backup.py list
docker compose exec backend python scripts/backup.py create
docker compose cp backend:/app/data/backups ./ae3gis-backups
```

To put one back, stop the backend first:

```bash
docker compose stop backend
docker compose run --rm --no-deps backend python scripts/backup.py restore <name from the list>
docker compose start backend
```

What was there is copied first, so you can go back. Labs started after the copy was
made are no longer known to AE3GIS: an admin finds and removes them in **Labs on this
host**.

To move to another server, start AE3GIS there, copy the file in, and restore it in the
same way:

```bash
docker compose cp ./ae3gis-backups/<name> backend:/app/data/backups/
```

## Update

```bash
git pull
./start.sh --prod
```

Running labs keep running. Captures, recordings and deploys in progress stop, so pick
a quiet moment. The database is copied before it is changed. To go back, check out the
version you had, restore the newest `before-upgrade` copy, and start again.

## Rootless Docker

Set the socket in `.env`, with your user's id from `id -u`:

```bash
AE3GIS_DOCKER_SOCKET=/run/user/1000/docker.sock
```

If deploys fail with `TUNSETIFF ... operation not permitted`, Docker keeps its own
network apart from its containers' plugin. Create
`~/.config/systemd/user/docker.service.d/ae3gis.conf`:

```ini
[Service]
Environment=DOCKERD_ROOTLESS_ROOTLESSKIT_DETACH_NETNS=false
```

then run `systemctl --user daemon-reload && systemctl --user restart docker`, which
restarts every container. To have AE3GIS start with the machine, also run
`loginctl enable-linger`.

With rootless Docker and Docker Desktop, all visitors appear to come from one address.
Ten wrong passwords for a username then block that username for everyone for five
minutes. A proxy in front (see HTTPS) avoids this.

## When something is wrong

- **It does not start:** `docker compose logs backend`.
- **A lab does not deploy:** click its status in the top bar for the steps and log.
- **Containers were left behind:** an admin sees every lab on this Docker in **Labs on
  this host**, and can remove the ones marked "leftover": those no topology uses.
