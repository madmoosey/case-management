from django.db import migrations, models


def carry_over_reviewer_only(apps, schema_editor):
    Transition = apps.get_model("rules_engine", "Transition")
    Transition.objects.filter(reviewer_only=True).update(who_may_act="reviewers")
    # Reviewers judge cases and do not put them forward, so in the default
    # workflow submitting is for everyone else. Like every rule, this can be
    # changed in the admin afterwards.
    Transition.objects.filter(action="submit", reviewer_only=False).update(
        who_may_act="non_reviewers"
    )


def restore_reviewer_only(apps, schema_editor):
    Transition = apps.get_model("rules_engine", "Transition")
    Transition.objects.filter(who_may_act="reviewers").update(reviewer_only=True)


class Migration(migrations.Migration):
    """"Reviewers only: yes or no" becomes a three-way choice, so that an
    action can also be closed to reviewers. `submit` is the first such action.
    """

    dependencies = [
        ("rules_engine", "0002_default_workflow"),
    ]

    operations = [
        migrations.AddField(
            model_name="transition",
            name="who_may_act",
            field=models.CharField(
                choices=[
                    ("anyone", "Anyone"),
                    ("reviewers", "Reviewers only"),
                    ("non_reviewers", "Non-reviewers only"),
                ],
                default="anyone",
                help_text="Whether the action is restricted by the user's reviewer role.",
                max_length=16,
            ),
        ),
        migrations.RunPython(carry_over_reviewer_only, restore_reviewer_only),
        migrations.RemoveField(model_name="transition", name="reviewer_only"),
    ]
