# User skills

A [`SkillRegistry`](api.md#skills) holds the skills your code ships. **User skills** are
the ones people write for themselves or for their team: rows of a model you own, read
and written through django-spec-agents' skills runtime (`django_spec_agents.skills`).
Hand `AGUIServer` the model's policy and the mount does three things with it:

- the `skills/` catalog lists each caller's stored skills beside the registry's;
- every run gets the caller's stored skills as deferred capabilities, and optionally
  the tools to author them;
- with `skill_editor=True`, a `skills/editor/` endpoint lists, creates, updates and
  turns off or on the skills the caller may write, and shows those they may only read.

## The model and its policy

The runtime ships an abstract model and a protocol; the tenant relation and the rules
are yours. A `SkillPolicy` answers three questions: which skills a request sees
(`visible`), whether it may save one (`can_write`), and where a new one goes
(`new_skill`). The three optional methods below it, `scope`, `place` and `name_taken`,
let people [share a skill and take it back](#sharing-a-skill-and-taking-it-back). A fourth, `managed`,
says [who manages a skill](#who-manages-a-skill). Write `can_write` as a plain method: an
`async def` one counts as a no.

```python
from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django_spec_agents.skills import AbstractSkill, InvalidSkillError


class Skill(AbstractSkill):
    organisation = models.ForeignKey("orgs.Organisation", on_delete=models.CASCADE)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE
    )

    @classmethod
    def skill_policy(cls):
        return SkillPolicy()


class SkillPolicy:
    def visible(self, request):
        org = request.user.membership.organisation
        mine = Q(owner=request.user) | Q(owner__isnull=True)
        # A personal skill first, so it shadows the company one of the same name.
        return Skill.objects.filter(mine, organisation=org).order_by(
            F("owner").asc(nulls_last=True), "pk"
        )

    def can_write(self, request, skill):
        membership = request.user.membership
        if skill.organisation_id != membership.organisation_id:
            return False
        if skill.owner_id is None:
            return membership.is_admin
        return skill.owner_id == request.user.pk

    def new_skill(self, request):
        org = request.user.membership.organisation
        return Skill(organisation=org, owner=request.user)

    def scope(self, request, skill):
        return "shared" if skill.owner_id is None else "personal"

    def place(self, request, skill, scope):
        if scope == "shared":
            skill.owner = None
            return
        creator = skill.created_by
        if (
            creator is None
            or not creator.is_active
            or not skill.organisation.membership_set.filter(user=creator).exists()
        ):
            raise InvalidSkillError(
                "Nobody would see this skill, so turn it off instead.", field="scope"
            )
        skill.owner = creator

    def name_taken(self, request, skill):
        same = Skill.objects.filter(
            organisation=skill.organisation, owner=skill.owner, name=skill.name
        )
        return same.exclude(pk=skill.pk).exists()
```

`can_write` does not look at the name. `name_taken` does, and its refusal says which field
to change, where one from `can_write` is a `403` that names none. Two requests can still
take one name at the same moment, so add a
[constraint for each scope](https://artui.github.io/django-spec-agents/skills/#refusing-a-name-that-is-taken)
too.

Then mount it:

```python
agent = AGUIServer(
    registry,
    skills=built_in_skills,
    skill_policy=Skill.skill_policy(),
    skill_editor=True,
    skill_authoring=True,
)
```

The policy reads `request.user`. A `get_user=` hook on the mount sets it before any
skills view runs, so a token-authenticated mount works the same way.

**The registry's names are reserved.** The mount wraps your policy so that a stored
skill can never take a name a `SkillRegistry` skill holds: the editor and the authoring
tools refuse it, through the runtime's `ReservedSkillNames` check. A policy that defines
its own `reserved_names` keeps them; the mount adds its names to yours.

**A scanner is the policy's.** Give the policy a `scanner` attribute (anything with
`scan(content, *, source="")` returning a result with `flagged` and `summary()`, such as
`pydantic-ai-harness`'s `ArtifactScanner`) and the mount passes it through its own
wrapper. A create or update whose description or body the scanner flags is refused
(needs django-spec-agents 0.24.0), the editor answers `400` with `"field"` set to
`description` or `body`, and a stored skill it flags is left out of a run:

```python
class SkillPolicy:
    scanner = ArtifactScanner()
    ...
```

## The catalog

!!! info "The contract"
    The wire shape is the web component's [skills contract](https://artui.github.io/agents-web-components/contract/skills/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

`GET skills/` returns the registry's entries, then the caller's stored skills: the
enabled ones `list_visible_skills` resolves (one per name, the first `visible` yields),
that are user-invocable. A stored entry is

```json
{"name": "triage", "title": "triage", "description": "Sort the inbox."}
```

and never carries a `prompt`. It also carries `managed` where the policy says
[who manages it](#who-manages-a-skill). Picking it sends `/triage`. A registry skill wins a name
both hold.

A model-invocable skill is offered to the model as a deferred capability, which it
loads when `/triage` asks for it. A skill that is user-invocable but not
model-invocable is never offered, so the mount reads it for the run itself. When the
latest user message opens with `/triage` and the caller can see such a skill, its body
joins that run's instructions.

## The editor

!!! info "The contract"
    The wire shape is the web component's [skill editor contract](https://artui.github.io/agents-web-components/contract/skill-editor/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

`skill_editor=True` mounts `skills/editor/` and `skills/editor/<id>/`. They are the one
place a skill's body reaches the browser, and only for a skill that `visible` shows the caller.

| Request | Answer |
| --- | --- |
| `GET skills/editor/` | `{"skills": [skill, ...]}`, every skill the caller sees and `can_write` admits, disabled ones included, and `createScopes` where the policy can place a skill |
| `GET skills/editor/?include=readonly` | the same, with the skills the caller sees and `can_write` does not admit, [each marked as read only](#skills-the-caller-may-only-read) |
| `POST skills/editor/` with a whole skill, and optionally `scope` | `201` and the created skill |
| `PUT skills/editor/<id>/` with a whole skill | `200` and the replaced skill (a rename is allowed; a `scope` is ignored) |
| `PATCH skills/editor/<id>/` with `{"enabled": false}` or `{"enabled": true}` | `200` and the skill, turned off or back on |
| `PATCH skills/editor/<id>/` with `{"scope": "shared"}` or `{"scope": "personal"}` | `200` and the skill, [shared or taken back](#sharing-a-skill-and-taking-it-back) |

A skill on the wire:

```json
{
  "id": "42",
  "name": "triage",
  "description": "Sort the inbox.",
  "body": "Read every unread message, then ...",
  "userInvocable": true,
  "modelInvocable": true,
  "enabled": true
}
```

A write sends `name`, `description` and `body`, with `userInvocable` and
`modelInvocable` optional (both default to `true`). `id` is the row's primary key as a
string.

An entry can also say whose skill it is. Give the policy a `scope` method, as the example
above does, and every entry the editor answers with carries `"scope"`, either
`"personal"` or `"shared"`.

The method is optional, and is the one django-spec-agents' `SkillScoping` protocol
declares (0.28.0); `SkillPolicy` itself does not require it. A policy without it, or one
whose method returns `None`, leaves the key out. `scope` describes a skill and grants nothing (`can_write` still decides who
may save it), and the `skills/` catalog does not carry it.

Every write goes through the runtime's `create_skill`, `update_skill`, `disable_skill`,
`enable_skill` and `change_skill_scope`, so the rules are the authoring tools' own:

| Status | When |
| --- | --- |
| `400` `{"error": "..."}`, `"field"` when one key broke it | the body is not a JSON object, a field has the wrong type, or a runtime rule breaks: the name is not kebab-case or is reserved, a description or body is empty, too long or flagged by the policy's `scanner`, the name is taken (`name_taken`), the skill cannot go in that `scope`, or a `PATCH` holds both `scope` and `enabled`, or neither |
| `403` `{"error": "..."}` | the policy's `can_write` refuses the write, or the skill in the scope asked for |
| `404` `{"error": "not found"}` | the `<id>` is one the caller cannot see, or sees and may not write, or was deleted while the request ran |
| `409` `{"error": "..."}` | the caller already sees the most enabled skills the runtime allows |
| `415` `{"error": "..."}` | a write whose content type is not `application/json` |

No error carries a skill's body. A `400` names the write's key that broke the rule in
`field` (`name`, `description`, `body`, `userInvocable`, `modelInvocable`, `enabled` or
`scope`), so the message can sit under that input; the key is absent when no one field
broke it (the body is not a JSON object, or a `PATCH` does not hold exactly one of its
keys), and then the message belongs beside the form.

Unlike the thread and attachment endpoints, the editor is CSRF-checked by default, so a
cross-site write without a token is refused with `403` whatever its content type. Only
an explicit `csrf_exempt=True` on the server exempts it; the server's unstated default
does not. Its writes must also be `application/json`, and are refused with `415`
otherwise.

### Skills the caller may only read

A person may use a skill that they may not change, such as a company skill. `GET
skills/editor/?include=readonly` lists those too, disabled ones included, each with `"editable": false` and its
whole text. An entry without `editable` is one the caller may write.

- **Whoever `visible` shows a skill can read its body this way.** Leave a skill out of `visible` if
  its text is not for that person.
- **Every write to it is refused** with a `404`, as before. `editable` only tells a page what to offer.
- **It offers no move**: where the policy can place a skill, its `scopes` is `[]`.
- **A request that does not ask gets none of them.** A page older than this offers Edit on every skill it is
  sent, so the plain list stays as it was.
- **To copy one**, a page sends its text in an ordinary `POST`. The copy is a new skill from
  `new_skill`, and later changes of the original do not reach it. Where `visible` yields a person's own
  skills first, as the example above does, a copy of the same name takes the original's place for them.

The mount's `get_user`, `authorize` and `require_authenticated` apply as on every request here.

### Who manages a skill

A skill that one team keeps for others can say so. Give the policy a `managed` method:

```python
from django_spec_agents import Managed


class SkillPolicy:
    def managed(self, request, row):
        return Managed(by="Northwind") if row.from_vendor else None
```

The skill's entry in the editor and in the `skills/` catalog then carries `"managed": {"by": "Northwind"}`, for a
page to show as "Managed by Northwind". `None`, an empty name and a policy without the method leave the key out.

`Managed` takes three more things, each optional and by keyword:

| Argument | In the answer |
| --- | --- |
| `reason="..."` | `"reason"`, a sentence or two of plain text: why, or what to do to have the skill changed |
| `link=ManagedLink(url="https://...", label="...")` | `"link": {"url", "label"}`, where to read more. A `url` that is not absolute `http` or `https`, or a blank label, leaves the link out |
| `custom={...}` | `"custom"`, your own keys for your page. Everyone who sees the skill can read them. Values that are not JSON leave it out |

- **It is a label and locks nothing.** `can_write` decides every write, so the team that manages a
  skill sees the label and may still edit it. No write can set it.
- **It is asked for each skill in a list**, so keep it from running a query each time.
- **A `managed` that raises costs only the label.** The list is still served, and a warning names the
  skill and the type of the error. An `async def managed` gives no label either, and django-spec-agents logs an error.

**On an editor page of your own**, ask `who_manages`, which these routes use too:

```python
from django_spec_agents import who_manages

managed = who_manages(Skill.skill_policy(), request, skill)
label = None if managed is None else f"Managed by {managed.by}"
```

It answers `None` for a policy without the method. Unlike the routes it lets an error of `managed` through. Ask only
about a skill that `visible` shows the caller. It may run a query, so call it off the event loop. It works the
same for a [widget](widgets.md#who-manages-a-widget) and its policy.

### Sharing a skill and taking it back

A policy with both `scope` and `place` can move a skill, and the editor then says what the
caller may do. A policy without either, or where one is `None`, sends neither key:

- **`scopes`**, on every skill: the scopes this caller may move it to, `[]` for none.
- **`createScopes`**, beside `skills` in the list: the scopes a create may name, the one
  `new_skill` gives first, `[]` when the caller may create nowhere.

```json
{
  "skills": [
    {
      "id": "42",
      "name": "triage",
      "description": "Sort the inbox.",
      "body": "Read every unread message, then ...",
      "userInvocable": true,
      "modelInvocable": true,
      "enabled": true,
      "scope": "personal",
      "scopes": ["shared"]
    }
  ],
  "createScopes": ["personal", "shared"]
}
```

Both are worked out by asking `place` on an unsaved copy, then `can_write` of the result,
except that taking a skill back does not ask `can_write` about the result. A scope that
`place` refuses is left out. So `place` runs for every skill in the list: if it reads
`created_by`, add `select_related("created_by")` to `visible`.

They promise only that the caller may ask. A taken name, a reserved one and a text the
scanner flags are found by the move itself, whose `400` names the field, so the person
reads the reason.

`PATCH` with `{"scope": "shared"}` shares the skill and `{"scope": "personal"}` takes it
back, through the runtime's
[`change_skill_scope`](https://artui.github.io/django-spec-agents/skills/#sharing-a-skill-and-taking-it-back).
Its text, flags and `enabled` stay as they were, and the scope it already has changes
nothing. A `POST` with `scope` creates the skill there, and without one where `new_skill`
says.

**Whose a skill is once taken back is `place`'s to decide.** The example gives it to the
person who created it, whoever takes it back. An admin who takes back a colleague's skill
still gets `200` and the skill, with `"scopes": []`, but can no longer reach it: the next
list does not have it. Read the list again after a move.

**A move sends no `ag_ui.skills_changed`.** That event exists only inside a run, so another
open page sees the move when it next reads the list. The next run reads the skills afresh.

## In a run

Every run of the mount gets `StoredSkills(policy, request)`: each enabled,
model-invocable skill the caller sees becomes a deferred capability, listed to the model
by name and description, its body loaded only when the model asks for it. A skill grants
no tools and no permissions; the tool guard and your authorization apply whatever its
body says.

`skill_authoring=True` adds the runtime's authoring tools (`list_skills`,
`create_skill`, `update_skill`, `disable_skill`, `enable_skill`) and its bundled
`create-skill` skill. The four writes are marked destructive, so with the tool guard on
each waits for the user's approval. A named agent's run gets only `list_skills`, and not the
`create-skill` skill, because `can_write` is asked about the person and not the agent.
Where the policy can place a skill, the `create_skill` tool also takes a `scope`, so the
approval card shows it. No tool moves a stored skill: that is a person's click in the
editor.

The run's request comes from `deps.call_context["request"]`, which the default deps
carry. A `deps_factory=` that builds its own deps must put the request there; a run
without it fails rather than quietly running without the caller's skills. An
`agent_factory=` builds its own agent and gets none of this wiring.

## Telling the page

When the authoring tools (`skill_authoring=True`) write a stored skill during a run, the
stream carries a `CUSTOM` event once the write commits:

```json
{"type": "CUSTOM", "name": "ag_ui.skills_changed", "value": {"name": "triage"}}
```

The name is `SKILLS_CHANGED_EVENT_NAME`. The page refetches its catalog on it. The
event names the skill and never carries its body. A write the policy refuses sends
nothing.

The event comes from those tools, not from the save: a save does not announce itself. A
tool of yours that saves a skill row during a run calls `announce_skill_changed(skill)` from
the thread that writes, inside the write's transaction, the way a connector tool calls
`announce_connector_changed` (see [Connectors](connectors.md)) and a routine tool publishes
its keys (see [Routines](routines.md)). The event streams once the write commits, and not
at all if it rolls back; outside a run the call does nothing:

```python
from django.db import transaction
from django_ag_ui.skills import announce_skill_changed


def rename_skill(skill: MySkill, name: str) -> None:
    with transaction.atomic():
        skill.name = name
        skill.save(update_fields=["name"])
        announce_skill_changed(skill)
```

An async tool runs this through `sync_to_async(..., thread_sensitive=True)`.

The editor's own writes send no event: there is no run stream to carry one, and its
response already is the answer.
