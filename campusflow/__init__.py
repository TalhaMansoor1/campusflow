"""CampusFlow - University Study Space & Resource Booking Platform.

Software Engineering course project, Universita degli Studi di Messina.
Layered/component architecture:
  domain       entities, value objects, state machine (no dependencies)
  patterns     Singleton, Observer, Strategy, Factory
  repositories Repository interfaces + in-memory/JSON/SQLite components
  adapters     Adapter pattern for calendar/notifications
  services     application services (SOA-style) + Facade
  api / cli    presentation layer (REST + web UI, command line)
  app          composition root, demo seed, reminder worker thread
"""
__version__ = "1.0.0"
