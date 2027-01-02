# AE3GIS v3

**An Agile Emulated Educational Environment for Guided Industrial Security Training.**

Draw a network in the browser, press Deploy, and it runs: every device is a real container
with a real terminal. AE3GIS is made for teaching network and industrial-control security,
from "how does a packet cross a router" to the attack on Ukraine's power grid, rebuilt as a
lab that students defend.

![A plant network in the editor: live traffic on its links, a tutorial beside it, and the terminal its steps run in](docs/images/editor.png)

- **Build** networks of sites, subnets and devices: routers, switches, firewalls, PLCs,
  HMIs, historians, attackers. Use the images that come with it or your own from Docker Hub.
- **Watch** them work: capture packets, follow live traffic and the values a PLC reports,
  make links slow or lossy, record CPU and memory.
- **Teach** with tutorials that run in the lab's own terminals, and with exercises that
  AE3GIS checks in each student's lab.
- **Run a class**: every student gets a lab of their own, and you see who needs help.
- **Record datasets**: labelled traffic for intrusion-detection research, as flows, features
  and pcaps.
- **Ask an AI agent** to build, explain or troubleshoot a lab, or let it tutor students
  without giving answers away (optional, off by default).

![An exercise: three of six goals met, checked in the student's own lab](docs/images/exercise.png)

Labs run on [Kathara](https://www.kathara.org) and plain Docker, on Linux and macOS, Apple
silicon included, without `sudo` or privileged containers.

## Try it

You need [Docker](https://www.docker.com/) (Desktop on macOS and Windows, or Engine on
Linux), and nothing else.

**Look around** with simulated labs and a sample class. No lab images are downloaded:

```bash
./start.sh --demo        # then open http://127.0.0.1:3000 and pick who to be
```

**Run real labs** on your own machine:

```bash
./start.sh               # then open http://localhost:3000
```

There is no sign-in by default and everyone who can open the page is an admin, which suits
your own machine and nothing else. Ctrl-C stops AE3GIS; labs that are up stay up, so destroy
them first.

**For a class**, run it as a server with accounts, HTTPS and backups:
[Hosting AE3GIS for a class](docs/HOSTING.md).

### Your first lab

1. In the library, open **Presets** and use **Two-Subnet Demo**: two computers, each behind
   its own router.
2. Press **Deploy**. The first time takes a few minutes, because it builds or downloads the
   images; after that it takes seconds. The badge beside it says **Deployed** when it is up.
3. Open the tutorial from the book icon in the top bar and press **Run** on each step. The
   commands go into a real terminal, where you can type your own as well.
4. Try the exercise next to it. It names goals instead of steps, and checks them in your lab.
5. Right-click a link to capture its packets or make it slow, or a device to open a terminal.
   **Destroy** removes the lab and can save it first.

On a link that speaks Modbus or IEC-104, a capture also shows what the devices report and who
changed it, here in the plant of the Industroyer preset:

![A capture's Values tab: the engineering workstation closed the breaker](docs/images/values.png)

The three ICS presets are the next step up. Each has a guide for the classroom:
[Industroyer and IEC-104](docs/ics-scenarios/scenario-b-classroom-walkthrough.md),
[the 2016 case study](docs/ics-scenarios/scenario-b2-classroom-walkthrough.md) and
[four ways in](docs/ics-scenarios/scenario-b3-classroom-walkthrough.md).

## Guides

| For | Read |
|---|---|
| Instructors | [Teaching with AE3GIS](docs/TEACHING.md): lessons, tutorials, exercises, the live class, grading |
| Whoever runs the server | [Hosting AE3GIS for a class](docs/HOSTING.md): settings, HTTPS, backups, updates |
| People with images of their own | [The AE3GIS image standard](docs/image-standard.md): how an image on Docker Hub becomes a device |
| Developers | [The architecture guide](docs/ARCHITECTURE.md): how a drawing becomes running containers, and where things go |
| Everybody | [The roadmap](docs/ROADMAP.md): what may come next |

## Security

AE3GIS controls Docker on the machine it runs on, and everyone with access can open a root
shell in a container there. With accounts off, that is everyone who can reach the page. Before
others can reach it, read [Hosting AE3GIS](docs/HOSTING.md), and give accounts only to people
you would let use that machine.

The attack tools and tutorials are for labs you own. They run inside your lab's network.

## Develop

```bash
./start.sh                                     # everything, with auto-reload

cd frontend && npm install && npm run dev      # the frontend alone, on :5173
npm run build && npm run test && npm run lint

cd backend && python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest && ruff check . && ruff format --check .
AE3GIS_ENGINE=fake python -m uvicorn main:create_app --factory --reload --port 8000   # no Docker needed
```

FastAPI and SQLite behind, React and React Flow in front. Start with the
[architecture guide](docs/ARCHITECTURE.md); its last sections say how to add a device type, a
validation rule or an endpoint. Pull requests run the same checks in CI, plus a browser test of
the demo and a real lab.

## License

[MIT](LICENSE).
