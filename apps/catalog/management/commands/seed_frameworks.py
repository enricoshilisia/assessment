"""Load framework content from frameworks/*.yaml.

Framework content is data (BUILD_PLAN §2.2), and YAML in git is what makes it
reviewable in a pull request and portable between environments — the answer to
the §16 "bus factor of one" risk.

Imports always land as drafts. ``--publish`` is a separate, deliberate act
because a published version is immutable and assessments pin it (§2.1).
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.catalog.models import Framework, FrameworkStatus
from apps.catalog.services import FrameworkImportError, import_framework, publish_framework


class Command(BaseCommand):
    help = "Import framework YAML from frameworks/ and optionally publish it."

    def add_arguments(self, parser):
        parser.add_argument("--file", help="Import one file rather than the whole directory.")
        parser.add_argument(
            "--publish",
            action="store_true",
            help="Publish after import. Published versions are immutable.",
        )
        parser.add_argument(
            "--overwrite",
            action="store_true",
            help="Replace an existing DRAFT of the same slug and version.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        directory = Path(settings.BASE_DIR) / "frameworks"
        if options.get("file"):
            paths = [Path(options["file"])]
        else:
            paths = sorted(directory.glob("*.yaml")) + sorted(directory.glob("*.yml"))

        if not paths:
            self.stdout.write(self.style.WARNING(f"No framework YAML found in {directory}"))
            return

        for path in paths:
            if not path.exists():
                self.stdout.write(self.style.ERROR(f"  {path} does not exist"))
                continue

            try:
                framework = import_framework(
                    path.read_text(encoding="utf-8"), overwrite=options["overwrite"]
                )
            except FrameworkImportError as exc:
                self.stdout.write(self.style.ERROR(f"  {path.name}: {exc}"))
                continue

            unmapped = framework.unmapped_control_count
            self.stdout.write(
                self.style.SUCCESS(
                    f"  {framework.name} v{framework.version}: "
                    f"{framework.pillars.count()} pillars, "
                    f"{framework.control_count} controls"
                )
            )
            if unmapped:
                # An unmapped control still scores, but it cannot roll up to the
                # portfolio dashboard, which is the point of the taxonomy.
                self.stdout.write(
                    self.style.WARNING(
                        f"    {unmapped} controls have no canonical mapping and will "
                        f"not appear in cross-customer analysis."
                    )
                )

            if options["publish"]:
                try:
                    publish_framework(framework, user=None)
                    self.stdout.write(self.style.SUCCESS("    published"))
                except ValueError as exc:
                    self.stdout.write(self.style.ERROR(f"    could not publish: {exc}"))

        published = Framework.objects.filter(status=FrameworkStatus.PUBLISHED).count()
        self.stdout.write(f"\n{published} published framework(s) available for assessment.")
