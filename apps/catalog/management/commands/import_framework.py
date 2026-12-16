"""Import a framework from YAML. BUILD_PLAN §9 Phase 1.

Frameworks live in git as YAML so they are reviewable in a pull request and
portable between environments — the §16 answer to a bus factor of one.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.catalog.services import FrameworkImportError, import_framework, publish_framework


class Command(BaseCommand):
    help = "Import a framework definition from a YAML file."

    def add_arguments(self, parser):
        parser.add_argument("path", type=str, help="Path to the YAML file.")
        parser.add_argument(
            "--overwrite",
            action="store_true",
            help="Replace an existing DRAFT of the same slug and version.",
        )
        parser.add_argument(
            "--publish",
            action="store_true",
            help="Publish immediately after import. Use only for seeding.",
        )

    def handle(self, *args, **options):
        path = Path(options["path"])
        if not path.exists():
            raise CommandError(f"No such file: {path}")

        try:
            framework = import_framework(
                path.read_text(encoding="utf-8"), overwrite=options["overwrite"]
            )
        except FrameworkImportError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {framework} as a draft: "
                f"{framework.pillars.count()} pillars, {framework.control_count} controls."
            )
        )

        unmapped = framework.unmapped_control_count
        if unmapped:
            self.stdout.write(
                self.style.WARNING(
                    f"{unmapped} control(s) have no canonical mapping and will not appear "
                    f"on the portfolio dashboard. Run seed_taxonomy first if this is "
                    f"unexpected."
                )
            )

        if options["publish"]:
            from django.contrib.auth import get_user_model

            publisher = get_user_model().objects.filter(is_superuser=True).first()
            try:
                publish_framework(framework, publisher)
            except ValueError as exc:
                raise CommandError(str(exc)) from exc
            self.stdout.write(self.style.SUCCESS(f"Published {framework}."))
