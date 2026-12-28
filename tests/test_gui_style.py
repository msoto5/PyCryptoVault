"""The look of the window: colors, icons, messages and empty states."""
import re

import pytest
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from gui import style
from gui.login import RegisterPage
from gui.style import GREEN, RED, Banner, Button, Rule, contrast, icon, on_window
from test_gui import (PASSWORD, USER, app, choose, clock, fill, in_page,  # noqa: F401
                      login, message, open_web, other, wait, window)
from vault_app import AuthSystem

THEMES = {"light": ("#f0f0f0", "#1a5fb4"), "dark": ("#323232", "#308cc6"),
          "yellow accent": ("#f0f0f0", "#ffd500")}


@pytest.fixture
def use_theme(app):  # noqa: F811
    before = app.palette()

    def use(name):
        background, accent = map(QColor, THEMES[name])
        palette = QPalette(background)
        palette.setColor(QPalette.ColorRole.Accent, accent)
        app.setPalette(palette)

    yield use
    app.setPalette(before)


def background(widget):
    """The color that is really drawn, near the left border."""
    image = widget.grab().toImage()
    return image.pixelColor(5, image.height() // 2)


### Colors and icons
@pytest.mark.parametrize("theme", THEMES)
def test_texts_can_be_read(use_theme, theme):
    use_theme(theme)
    button = Button("Copy", look="primary")
    assert contrast(background(button), QColor("white")) >= 4.5
    danger = Button("Delete", look="danger")
    color = danger.palette().buttonText().color()
    assert contrast(danger.palette().button().color(), color) >= 4.5
    window = QColor(THEMES[theme][0])
    assert all(contrast(on_window(c), window) >= 4.5 for c in (RED, GREEN))
    for error in (False, True):
        banner = Banner()
        banner.show_text("text", error)
        assert contrast(banner.palette().window().color(),
                        banner.palette().windowText().color()) >= 4.5


def test_colors_follow_the_system(use_theme, window, other):  # noqa: F811
    use_theme("dark")
    page = open_web(window)

    def look():
        return (page.delete_secret_button.palette().buttonText().color().name(),
                page.first_container_button.palette().window().color().name(),
                background(page.copy_button).name(),
                page.container_list.item(0).icon().pixmap(20, 20).toImage(),
                page.edit_secret_button.icon().pixmap(20, 20).toImage())

    dark = look()
    use_theme("light")
    wait(lambda: all(a != b for a, b in zip(dark, look())))
    use_theme("dark")
    wait(lambda: look() == dark)


def test_every_icon_exists_and_has_a_license(app):  # noqa: F811
    used = set()
    for path in style.ICONS.parent.glob("*.py"):
        used |= set(re.findall(r'"([a-z]+(?:-[a-z]+)*)"', path.read_text()))
    files = {path.stem for path in style.ICONS.glob("*.svg")}
    assert files <= used    # There are no others
    for name in files:
        image = icon(name).pixmap(20, 20).toImage()
        assert any(image.pixelColor(x, y).alpha() for x in range(image.width())
                   for y in range(image.height())), name
    assert "ISC License" in (style.ICONS / "LICENSE").read_text()


### Requirements of a new user
def states(rules):
    return [rule.met for rule in rules]


def test_requirements_are_marked_while_writing(app):  # noqa: F811
    form = RegisterPage()
    assert set(states([*form.username_rules, *form.password_rules, form.same])) == {None}
    form.password.setText("abcdefghij")     # Without a username yet
    assert states(form.password_rules) == [True, True, False, False, False, True]
    form.username.setText("1 user")
    assert states(form.username_rules) == [False, False]
    form.username.setText("ABC")
    assert states(form.username_rules) == [True, True]
    assert states(form.password_rules) == [True, True, False, False, False, False]
    form.password.setText(PASSWORD)
    form.confirmation.setText(PASSWORD[:-1])
    assert all(states(form.password_rules)) and form.same.met is False
    form.confirmation.setText(PASSWORD)
    assert form.same.met
    form.clear_passwords()      # Nothing about them is left
    assert set(states([*form.password_rules, form.same])) == {None}


def test_requirements_do_not_depend_on_the_color(app):  # noqa: F811
    rule = Rule("At least one digit")
    seen = set()
    for met in (None, True, False):
        rule.set_met(met)
        seen.add((rule._icon.name, rule._label.accessibleName()))
    assert len({name for name, _ in seen}) == len({text for _, text in seen}) == 3


@pytest.mark.parametrize("password, valid", [
    (PASSWORD, True), ("Short!1ab", False), ("CONTRASENA-1234!", False),
    ("contrasena-1234!", False), ("Contrasena-abcd!", False),
    ("Contrasena12345", False), (f"Aa-{USER.upper()}-12345", False)])
def test_password_is_valid_if_it_meets_every_requirement(password, valid):
    met = [rule(password, USER) for rule in AuthSystem.PASSWORD_RULES.values()]
    assert AuthSystem.validate_password(password, USER) == valid == all(met)
    assert met.count(False) == (not valid)      # Each case breaks only one


### Messages
def test_only_the_failures_are_shown_as_errors(window, other):  # noqa: F811
    banner = window.login_page.message
    fill(window.login_page, USER, "wrong")
    wait(lambda: not window.runner.busy and banner.text())
    assert banner.is_error and banner.isVisible()

    login(window)
    window.system.locked.emit()
    wait(lambda: in_page(window, window.login_page))
    assert "locked" in banner.text() and not banner.is_error

    login(window)
    choose(window.vault_page.user_button, "Log out")
    wait(lambda: in_page(window, window.login_page))
    assert not banner.text() and not banner.isVisible()

    login(window)
    other.delete_user()
    window.vault_page.reload_button.click()
    wait(lambda: in_page(window, window.login_page))
    assert banner.is_error


### Empty lists
def test_first_steps(window, app):  # noqa: F811
    window.show_register()
    form = window.register_page
    form.confirmation.setText(PASSWORD)
    form.username.setText(USER)
    form.password.setText(PASSWORD)
    form.submit()
    page = window.vault_page
    wait(lambda: in_page(window, page) and page.first_container_button.isVisible())
    page.first_container_button.click()
    dialog = next(d for d in window.children() if hasattr(d, "submitted"))
    dialog.name.setText("web")
    dialog.save_button.click()
    wait(lambda: page.container and page.first_secret_button.isVisible())
    assert page.count_label.text() == "0 secrets"
    page.first_secret_button.click()
    dialog = next(d for d in window.children()
                  if hasattr(d, "submitted") and d.isVisible())
    dialog.name.setText("mail")
    dialog.save_button.click()
    wait(lambda: page.secrets)
    assert page.count_label.text() == "1 secret"
    assert not page.first_secret_button.isVisible()


def test_first_container_is_not_offered_if_there_are_some(window, other):  # noqa: F811
    login(window)
    page = window.vault_page
    assert not page.first_container_button.isVisible()
    page.filter.setText("nothing")      # Nor if none matches
    assert not page.first_container_button.isVisible()


### Buttons
def test_buttons_without_a_text_have_a_name(window, other):  # noqa: F811
    page = open_web(window)
    unnamed = [b for b in page.findChildren(QPushButton) if b.isVisible() and not b.text()]
    assert page.reload_button in unnamed and page.container_button in unnamed
    assert all(b.accessibleName() and b.toolTip() for b in unnamed)


def test_revealed_content_does_not_move_the_buttons(window, other):  # noqa: F811
    page = open_web(window)
    QTest.qWait(50)
    before = page.mapFromGlobal(page.copy_button.mapToGlobal(page.copy_button.rect().topLeft()))
    page.toggle()
    QTest.qWait(50)
    assert page.revealed and before == page.mapFromGlobal(
        page.copy_button.mapToGlobal(page.copy_button.rect().topLeft()))
