"""The entry point that makes ``qt`` a window system OpenGLContext can open

OpenGLContext finds window systems in other distributions through the
``openglcontext.windowsystems`` entry-point group, reading the name and the
import path from the installed metadata without importing anything.  A
declaration naming a class that has moved, or one that is not a
``WindowSystem``, is found by nothing until somebody asks for ``qt`` and is
told it will not import.
"""
import pytest
from OpenGL.plugins import importByName
from OpenGLContext import windowsystem
from OpenGLContext.windowsystem.base import WindowSystem

from OpenGLContext_qt.windowsystem import QtWindowSystem

from conftest import declaredEntryPoints

GROUP = 'openglcontext.windowsystems'


def declared():
    return declaredEntryPoints()[1].get(GROUP, {})


def test_the_project_declares_the_qt_window_system():
    assert declared().get('qt') == 'OpenGLContext_qt.windowsystem:QtWindowSystem'


def test_it_declares_the_gl_and_the_vulkan_window_systems_and_no_other():
    assert list(declared()) == ['qt', 'vulkan-qt']


def test_the_vulkan_path_loads_the_vulkan_window_system_class():
    pytest.importorskip('OpenGLContext.windowsystem.presented', reason='the engine has no Vulkan window systems')
    from OpenGLContext_qt.vulkanwindow import QtVulkanWindowSystem  # noqa: PLC0415 needs an engine with the Vulkan backend, skipped above where it has none

    loaded = importByName(declared()['vulkan-qt'].replace(':', '.'))
    assert loaded is QtVulkanWindowSystem
    assert loaded.name == 'vulkan-qt'
    assert loaded.apis == frozenset(['vulkan'])


def test_the_declared_path_loads_the_window_system_class():
    """Resolved the way the engine resolves a registered path."""
    loaded = importByName(declared()['qt'].replace(':', '.'))
    assert loaded is QtWindowSystem
    assert issubclass(loaded, WindowSystem)
    assert loaded.name == 'qt'


def test_the_engine_loads_it_by_name():
    assert windowsystem.load('qt') is QtWindowSystem
