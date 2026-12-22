"""A real GTK window for the Computer MCP test on a private Xvfb display."""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

if __name__ == "__main__":
    window = Gtk.Window(title="Print preview")
    window.set_decorated(False)
    window.set_default_size(400, 240)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    window.add(box)
    box.add(Gtk.Button(label="Print document"))
    box.add(Gtk.CheckButton(label="Double sided", active=True))
    box.add(Gtk.Entry(text="private entry"))
    box.add(Gtk.Entry(text="private password", visibility=False))
    window.show_all()
    window.get_window().focus(Gdk.CURRENT_TIME)
    Gtk.main()
