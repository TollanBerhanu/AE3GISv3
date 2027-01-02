# Teaching with AE3GIS

For instructors. It takes you from an empty library to a graded class. If nobody has set up
the server yet, that comes first: [Hosting AE3GIS for a class](HOSTING.md).

To see all of this with a class already at work, download AE3GIS to your own computer (it needs
Docker), run `./start.sh --demo` and pick the instructor.

AE3GIS says **device** for anything you can put in a network, and some places say *node*: a PC, a
server, a PLC, and the routers and switches too.

## The short version

1. **Students** → *Class settings* → turn on **Students can join**, and share the join code.
2. Make a lesson: start from a **preset**, or draw a network of your own.
3. Add a tutorial, an exercise, or both. Deploy it and go through it yourself once.
4. In **My topologies**, turn on the lesson's **Publish** switch.
5. While they work, watch **Students** → **Live**. Afterwards, read their work from the
   lesson's card in the **Lessons** section.

What your students do: sign in, open the lesson, press **Deploy** and wait until the lab runs,
then follow the tutorial, or press **Start** on the exercise. Start stays grey until the lab runs.

## Your class

Students open `http://<your server>/login`, choose **Join class** and type your join code. The
code is yours alone and puts them in your class. Turn sign-up off once everybody is in; the
accounts stay.

A student who forgot their password asks you: open them in the **Students** list and press
**Reset password**. You get a temporary one, shown once, and they choose their own when they
sign in.

Every lab runs on the server, not on the students' computers. By default each student can run
one at a time. Before a lesson with many devices, ask whoever runs the server whether there is
room for the whole class.

## Lessons

A lesson is a topology you publish. Each student who opens it works in **their own copy**: they
can break it, change it and start over without touching yours or anybody else's.

**Starting from a preset** is the quickest way. Use one, change what you like, publish it.
The ICS presets need the images of the `tollan` Docker Hub registry, which a new server has; the
card says so if yours doesn't, and an admin can add it under **Images**.

| Preset | For |
|---|---|
| Two-Subnet Demo | A first lesson: how packets cross routers. About 15 minutes |
| ICS Scenario B | An attack on a small plant over IEC-104, and Industroyer |
| ICS Scenario B2 | The 2016 attack on Ukraine's grid as a case study, step by step along the ICS Cyber Kill Chain |
| ICS Scenario B3 | The same plant in a shorter story, where every step uses another weakness |
| Dataset Demos | Recording labelled traffic; no tutorial or exercise |

The **Guide** link on an ICS preset is a walkthrough for the classroom. The repository is
public, and so are the presets' answers: change the questions, or use
[values of their own](#values-of-their-own), when it counts for a grade.

**Before class**, deploy the lesson once yourself: the green **Deploy** button at the top right,
which saves too. That builds or downloads its images, which can take minutes the first time and
would otherwise happen while thirty students wait. **Destroy**, in the same place, stops the lab
again and asks whether to keep what was done in it.

### Drawing a network

1. **Add a site**, such as "Plant", and a **subnet** inside it. Every device sits in a subnet, and
   each subnet comes with its router and its switch, already connected.
2. Drag devices from the list on the left onto the subnet.
3. **Connect them.** A new device isn't connected to anything: drag a line from the edge of its
   card to the switch.
4. To let two subnets talk, connect their **routers** the same way. The routes follow by themselves.
5. **Expand all** shows every device at once, and **Layout** → *Tree* tidies up.

**Issues** in the panel on the right lists what is missing, such as a device without a
connection. A device you add while the lab is running joins it at the next deploy, and the editor
says so.

### Tutorials

More → **Tutorials…** → *New tutorial*. A tutorial is a page of notes (Markdown) and commands.
Each command belongs to a device, and **Run** types it into that device's real terminal, so a
later step carries on where an earlier one left off, such as inside an `ssh`. Good to know:

- A command can have an explanation that opens under it. While you edit, the small icon beside
  **Run** has the AI write one (if the server has the agent), for you to check and change. Students
  with the tutor can ask about any command there.
- **Lab setup** holds commands that run out of sight when the student presses *Configure lab*,
  and traffic that keeps flowing in the background.
- Press **Done** and go through it as a student would. What you have to guess, they can't.

### Exercises

More → **Exercises…** → *New exercise*. A tutorial shows the steps; an exercise names goals and
lets students find the way. A goal is one of:

| Goal | Met when |
|---|---|
| Can reach / Can't reach | One device can (or can't) reach another, by ping or on a port |
| Command | A command on a device succeeds, or prints a text |
| Multiple choice, Short answer | The answer is right |
| Written answer | You have read it and marked it |

Check the **result**, not the way there: "the HMI still reaches the PLC" lets a student solve it
in any honest way. A goal's **…** menu adds the rest: a hint (you see who opened it), an
explanation that shows once the goal is met, and a solution, the commands your own test runs. After
Submit every hint and explanation shows.

Under **More options**: a time limit (going over is marked, nothing locks), whether the tutor may
help, whether results show while they work or only after Submit, and commands that prepare each
student's lab.

Before you publish:

- **Test** runs each goal's solution in your lab and then its check. It finds goals that can't be
  met, and goals that are met before anybody did anything. It leaves the lab solved, so destroy and
  deploy it before you test again.
- **Try with an AI student…**, in the saved exercise's **…** menu, has an AI do the exercise in a
  lab of its own, seeing only what a student sees. It tells you which goals it met and which words
  left it guessing. Needs the agent.

**Draft one with the agent…**, in the list's **…** menu (**Draft one…** while there is none yet),
writes a first version for you to edit, from a tutorial for example. It is never saved or published
by itself.

Students never receive the checks or the accepted answers, and hints only when they open them or
have submitted.

![An exercise as a student sees it](images/exercise.png)

### Values of their own

An answer that is the same for everyone gets passed around. Under **More options** →
*Different for each student*, name a value, such as `port` (a number from 8000 to 8999) or `flag`
(a random code), and write `{{port}}` or `{{flag}}` where it goes: in the instructions, goals,
answers, commands and a goal's port box. Each student then has their own, and somebody else's is
wrong. The results show you which values each student had.

You can change one later. Who has started or submitted keeps the value they began with; who starts
after that, or starts over, gets the new one.

### Changing a lesson while students work

Save, and their copies hear about it. What it costs them depends on what you changed:

| You changed | They see | They lose |
|---|---|---|
| Only text (a tutorial, names, notes) | "Your instructor changed the tutorial" and a button that opens it with the changes marked | Nothing; their lab keeps running |
| The network or its devices | "There is a new version of this lesson", to get when they are ready | Their own changes to the copy and the files in its lab. Answers, results, comments and checkpoints stay. They deploy again, and in the middle of an exercise press **Prepare lab** |
| An exercise | The new version right away | Nothing. A goal whose check changed has to be checked again |

**Stop publishing** removes the students' copies and destroys their labs. Their exercise results
and the labs they submitted stay with you.

## During class

**Students** → **Live** lists who is here, what each is working on and who needs you first:
those who asked for help, and those who seem stuck, with the reason.

![The live class: kim asked for help, jordan is halfway, sam's work can be read](images/live-class.png)

From there you can:

- open a student's lab and type in its terminals with them;
- write to one student or to the whole class;
- **Pause class**: labs freeze, exercise clocks stop, and nobody can type until you resume.
  A long pause can drop connections that were open;
- **Stop labs…** at the end, saved or not. Students are told which, but not before it happens:
  write to the class first.

Students ask for help with the hand button in their top bar, and you hear of it on whatever page you
are. While you have a terminal open in a student's lab, they see that you are there.

**The clock** of an exercise runs from Start to Submit, through breaks and with the lab stopped.
Only a pause stops it. For an exercise over two lessons, leave out the time limit.

**The tutor** (*Class settings* → **Tutor for students**, if the server has the agent) explains
their lab and gives hints, changes nothing, and steps aside during exercises that leave it out.
You can read your students' chats.

## Grading

The lesson's card under **Lessons** says how much there is to read. It opens the results: a row per
student, a column per goal, the first try or the latest. AE3GIS counts goals met; it has no points
or weights. Open a row to:

- read their answers, mark written ones and leave comments, which the student is told about;
- see how long each goal took, how often they tried and which hints they opened;
- **Open lab**: the lab as it was when they submitted it, in a copy of your own. Press **Resume** to
  start it. Files and settings are there; programs they had started are not. The copy stays in *My
  topologies* until you delete it.

![A student's work in the results, with a comment on the last answer](images/results.png)

**Download** writes a CSV for your spreadsheet: a row per try with its times, which goals were met,
each student's own values and your comments. Their answers can only be read in AE3GIS.

Students can start over, and every try counts as one of its own. The table shows their first try
until you switch, because that is the one they did by themselves.

## Working with other instructors

An admin adds instructors and other admins in the **Staff** section. Instructors see their own
topologies and students; admins see everything. To hand a lesson to a colleague, export it (in the
editor, More → *Export design (JSON)*) and its exercises, which are a file of their own (the
exercise list's **…** menu → *Export exercises*), and have them import both. When an instructor leaves, the
admin chooses who takes over their topologies and students.
