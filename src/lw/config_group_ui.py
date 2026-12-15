"""[lw] Render folded config groups as clickable section headers in ok-script 3 config forms.

The framework has no group widget, so a group (see ``config_group``) would show a Yes/No
switch. ``GroupHeaderEditor`` keeps the editor contract the form listens to
(``value_changed`` with the new bool, ``update_value`` on reset) but looks like the task
list section header: whole row clickable, chevron on the right, collapsed whenever the
form is built.

The form indents every sub config by one fixed step, so nested groups would render flat;
``_mark_sub_config`` adds ``depth - 1`` extra steps to restore the hierarchy.
"""

from functools import wraps

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy

from src.lw.config_group import config_group_depth, is_config_group

CHEVRON_SIZE = 14


def _editor_classes():
    # Imported lazily: the kit needs a QApplication and is absent without the Qt UI.
    from ok.ui.qt.kit.icons import icon as kit_icon
    from ok.ui.qt.kit.theme import theme
    from ok.ui.qt.tasks.config_editors import ConfigEditor

    class GroupHeaderEditor(ConfigEditor):
        """A setting row that expands or collapses the rows of its group."""

        def __init__(self, config_desc, config, key):
            self.chevron = QLabel()
            self.chevron.setFixedSize(CHEVRON_SIZE, CHEVRON_SIZE)
            # Without a fixed policy the row stretches the control to the whole control column.
            self.chevron.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            super().__init__(config_desc, config, key, self.chevron)
            # Same as the task list sections: every freshly built form starts collapsed.
            if self.config.get(self.key):
                self.config[self.key] = False
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            theme.changed.connect(self._refresh_chevron)
            self._refresh_chevron()

        def is_expanded(self):
            return bool(self.config.get(self.key))

        def toggle(self):
            self.update_config(not self.is_expanded())
            self._refresh_chevron()

        def update_value(self):
            self._refresh_chevron()

        def mouseReleaseEvent(self, event):
            inside = self.rect().contains(event.position().toPoint())
            if event.button() == Qt.MouseButton.LeftButton and inside:
                self.toggle()
                event.accept()
                return
            super().mouseReleaseEvent(event)

        def _refresh_chevron(self, *args):
            name = "chevron-up" if self.is_expanded() else "chevron-down"
            pixmap = kit_icon(name, "text_tertiary", 2).pixmap(
                QSize(CHEVRON_SIZE, CHEVRON_SIZE), self.devicePixelRatioF())
            self.chevron.setPixmap(pixmap)

    return GroupHeaderEditor


def install_config_group_widgets():
    """Route folded groups in task config forms to ``GroupHeaderEditor``."""
    from ok.ui.qt.kit.cards import SUB_ROW_INDENT
    from ok.ui.qt.tasks import config_form

    original_editor = config_form.config_editor
    if getattr(original_editor, "_lw_config_group", False):
        return
    group_header_editor = _editor_classes()

    @wraps(original_editor)
    def config_editor(config_type, config_desc, config, key, value, task):
        the_type = config_type.get(key) if config_type is not None else None
        if is_config_group(the_type):
            return group_header_editor(config_desc, config, key)
        return original_editor(config_type, config_desc, config, key, value, task)

    config_editor._lw_config_group = True
    config_form.config_editor = config_editor

    form_class = config_form.ConfigForm
    original_mark = form_class._mark_sub_config

    @wraps(original_mark)
    def mark_sub_config(self, widget):
        original_mark(self, widget)
        extra = config_group_depth(self.config_type, getattr(widget, "key", None)) - 1
        if extra > 0:
            layout = widget.layout()
            margins = layout.contentsMargins()
            layout.setContentsMargins(margins.left() + extra * SUB_ROW_INDENT,
                                      margins.top(), margins.right(), margins.bottom())

    form_class._mark_sub_config = mark_sub_config
