"""Formularios de alta de club, registro de usuario, invitación de miembros y contraseñas."""
from types import SimpleNamespace

from allauth.account.forms import ChangePasswordForm, ResetPasswordForm, ResetPasswordKeyForm, SetPasswordForm
from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.password_validation import MinimumLengthValidator, get_default_password_validators
from django.template.loader import render_to_string
from django.utils.translation import gettext, gettext_lazy as _

from team.forms import default_time_field
from team.models import Team
from .blocklist import is_blocked
from .images import clean_photo_field
from .competitions import CHOICES as COMPETITION_CHOICES, COMPETITIONS, get_competition
from . import ratelimit
from .models import Membership
from .services import club_of
from .validators import plain_text, player_name

User = get_user_model()


class LoginForm(AuthenticationForm):
    """Formulario de inicio de sesión con el error de credenciales en una frase corta."""

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": _("Usuario o contraseña incorrectos. Revisa las mayúsculas."),
    }


def password_min_length():
    """Longitud mínima de MinimumLengthValidator en AUTH_PASSWORD_VALIDATORS (8 si no está)."""
    for validator in get_default_password_validators():
        if isinstance(validator, MinimumLengthValidator):
            return validator.min_length
    return 8


def password_rules(user=None):
    """
    Lista de requisitos de la contraseña (includes/password_rules.html) que
    static/js/password.js va marcando mientras se escribe. ``user``: cuenta cuya
    contraseña se cambia, para avisar si la nueva se parece a su usuario o email
    cuando el formulario no tiene esos campos.
    """
    return render_to_string("includes/password_rules.html", {
        "min_length": password_min_length(),
        "user": user,
    })


class ClubForm(forms.Form):
    """Datos del club nuevo (el espacio de una competición) y de su equipo propio.

    ``competitions`` son las fichas que se pueden elegir (las que la cuenta aún no tiene); la
    división tiene que ser de la competición elegida.
    """
    competition = forms.ChoiceField(label=_("Competición"), choices=COMPETITION_CHOICES, widget=forms.RadioSelect,
                                    required=False,
                                    error_messages={"invalid_choice": _("Ya tienes equipo en esa competición: elige otra.")},
                                    help_text=_("Cada competición lleva su propio equipo, con sus jugadores, rivales y "
                                                "enfrentamientos. Puedes tener un equipo en cada competición."))
    name = forms.CharField(label=_("Nombre del equipo"), max_length=100)
    location = forms.CharField(label=_("Sede"), max_length=100)
    # Categoría y nacionalidad vienen rellenas con lo más habitual (Masculino, España); la división la elige el usuario.
    gender = forms.ChoiceField(label=_("Categoría"), choices=[("", _("Elige una opción"))] + Team.GENDERS,
                               initial=Team.MALE, help_text=_("Los jugadores del club tendrán esta categoría."))
    country = forms.ChoiceField(label=_("Nacionalidad del equipo"), choices=[("", _("Elige una opción"))] + Team.COUNTRIES,
                                initial="ES",
                                help_text=_("País en el que juega, por ejemplo España."))
    # Se pide solo si la competición elegida tiene divisiones (``clean``); la marca ``required`` del
    # campo la pone ``__init__`` y la ajusta register-wizard según la competición.
    division = forms.ChoiceField(label=_("División"), choices=[("", _("Elige una opción"))] + Team.DIVISIONS, required=False,
                                 help_text=_("Nivel en el que juega el equipo en su competición."))
    photo = forms.ImageField(label=_("Escudo del equipo"), required=False)

    def __init__(self, *args, competitions=None, **kwargs):
        """Limita las competiciones a ``competitions`` y los nombres a texto plano (core.validators)."""
        super().__init__(*args, **kwargs)
        # clean_photo_field anota en ``instance`` la validación de la foto; aquí aún no hay equipo.
        self.instance = SimpleNamespace()
        competitions = list(competitions or COMPETITIONS.values())
        self.fields["competition"].choices = [(c.code, c.name) for c in competitions]
        self.fields["competition"].initial = competitions[0].code
        plain_text(self, "name", "location")
        self.fields["name"].widget.attrs["placeholder"] = _("Tu equipo")
        self.fields["location"].widget.attrs["placeholder"] = _("Club o dirección")
        self.fields["default_time"] = default_time_field()
        if self.rules.divisions:
            self.fields["division"].widget.attrs["required"] = True

    @property
    def rules(self):
        """Ficha de la competición elegida (la primera disponible si aún no hay una válida)."""
        code = (self.data.get(self.add_prefix("competition")) or self.initial.get("competition")
                or self.fields["competition"].initial)
        if code not in dict(self.fields["competition"].choices):
            code = self.fields["competition"].initial
        return get_competition(code)

    def clean_photo(self):
        """Valida, reduce y pasa a WebP el escudo antes de guardarlo (core/images.py)."""
        return clean_photo_field(self)

    def clean_competition(self):
        """Sin competición, la SNP; tiene que ser una en la que la cuenta aún no tenga espacio."""
        code = self.cleaned_data.get("competition") or "snp"
        if code not in dict(self.fields["competition"].choices):
            raise forms.ValidationError(_("Ya tienes equipo en %(competition)s: elige otra competición.")
                                        % {"competition": get_competition(code).name})
        return code

    def clean(self):
        """La competición tiene que jugarse en el país elegido y la división, si tiene, ser suya."""
        cleaned = super().clean()
        code, division, country = cleaned.get("competition"), cleaned.get("division"), cleaned.get("country")
        if not code:
            return cleaned
        rules = get_competition(code)
        if country and not rules.plays_in(country):
            self.add_error("country", _("%(competition)s no se juega en ese país: elige otro o cambia de competición.")
                           % {"competition": rules.name})
        if not rules.divisions:
            cleaned["division"] = ""
        elif not division:
            if not self.has_error("division"):
                self.add_error("division", self.fields["division"].error_messages["required"])
        elif division not in rules.divisions:
            self.add_error("division", _("Elige una división de %(competition)s.") % {"competition": rules.name})
        return cleaned


class CaptainPlayerForm(forms.Form):
    """
    Nombre y apellidos del capitán al registrar el club: con ellos se crea su jugador,
    enlazado a su cuenta. Deben coincidir con los de SNP para que se le asignen los puntos.
    """
    name = forms.CharField(label=_("Nombre"), max_length=100)
    last_name = forms.CharField(
        label=_("Apellidos"), max_length=100,
        help_text=_("Escríbelos exactamente como aparecen en SNP."),
    )

    def __init__(self, *args, **kwargs):
        """Los nombres solo admiten texto plano (core.validators)."""
        super().__init__(*args, **kwargs)
        player_name(self, "name", "last_name")


class CaptainSnpForm(forms.Form):
    """
    Cómo se crea el jugador del capitán al registrar el club: escribiendo su nombre
    (CaptainPlayerForm) o conectando su cuenta de SNP, que trae todo el equipo con sus
    puntos; después elige cuál de esos jugadores es él. El usuario y la contraseña solo
    son obligatorios con la opción de SNP.
    """
    MANUAL = "manual"
    SNP = "snp"
    MODES = [
        (SNP, _("Conectar mi cuenta de SNP y traer mi equipo")),
        (MANUAL, _("Escribir mi nombre y apellidos")),
    ]
    mode = forms.ChoiceField(label=_("¿Cómo quieres empezar?"), choices=MODES, initial=SNP,
                             required=False, widget=forms.RadioSelect)
    username = forms.CharField(label=_("Usuario o correo de SNP"), max_length=150, required=False)
    password = forms.CharField(
        label=_("Contraseña de SNP"), required=False, widget=forms.PasswordInput(render_value=False),
        help_text=_("Se guarda cifrada. Con ella actualizamos los puntos SNP de tu equipo cada semana."),
    )

    def __init__(self, *args, **kwargs):
        """El usuario y la contraseña no los autocompleta el navegador con los de Zyra."""
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs["autocomplete"] = "off"
        self.fields["password"].widget.attrs["autocomplete"] = "new-password"

    @property
    def uses_snp(self):
        """True si el capitán ha elegido conectar su cuenta de SNP (según lo enviado)."""
        return self.data.get(self.add_prefix("mode")) == self.SNP

    def clean(self):
        """Con la opción de SNP, el usuario y la contraseña son obligatorios."""
        cleaned = super().clean()
        if cleaned.get("mode") == self.SNP:
            if not cleaned.get("username", "").strip():
                self.add_error("username", _("Escribe tu usuario de SNP."))
            if not cleaned.get("password"):
                self.add_error("password", _("Escribe la contraseña de SNP."))
        return cleaned


class SignUpForm(UserCreationForm):
    """
    Registro de una cuenta con usuario, email y contraseña (al registrar un club o desde
    una invitación). El email no puede estar ya en uso ni bloqueado.
    """
    email = forms.EmailField(
        label=_("Email"), help_text=_("Te enviaremos la confirmación del registro. También puedes usarlo para iniciar sesión."),
    )

    # Mensajes para la carrera en la que otro registro crea el usuario o el email entre validar y guardar.
    USERNAME_TAKEN = _("Ya existe un usuario con ese nombre. Elige otro.")
    EMAIL_TAKEN = _("Ya hay una cuenta con este email: inicia sesión con ella.")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def __init__(self, *args, **kwargs):
        """Traduce las etiquetas y añade la lista de requisitos de la contraseña."""
        super().__init__(*args, **kwargs)
        # UserCreationForm pone el foco en el usuario, pero en el alta de club ese campo va
        # después de los datos del club y la página saltaba hasta él al abrirse (y en el
        # móvil abría el teclado). La página empieza arriba, sin foco en ningún campo.
        self.fields["username"].widget.attrs.pop("autofocus", None)
        self.fields["username"].label = _("Usuario")
        self.fields["username"].help_text = _("Letras, números y @ . + - _ (máximo 150).")
        self.fields["password1"].label = _("Contraseña")
        # Lista de requisitos que static/js/password.js va marcando mientras se escribe.
        self.fields["password1"].help_text = password_rules()
        self.fields["password1"].widget.attrs["data-password-rules"] = "password-rules"
        self.fields["password2"].label = _("Repite la contraseña")
        self.fields["password2"].help_text = ""

    def clean_email(self):
        """Normaliza el email a minúsculas y rechaza los que ya tienen cuenta o están bloqueados."""
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(gettext("Ya hay una cuenta con este email: inicia sesión con ella."))
        if is_blocked(email):
            raise forms.ValidationError(gettext("Este email no puede registrarse en Zyra."))
        return email

    def report_taken(self):
        """Ver ``_report_taken``: se llama tras un ``IntegrityError`` al guardar."""
        return _report_taken(self)


def _report_taken(form):
    """
    Añade al formulario el error del campo que chocó con la base de datos al guardar (usuario o email).

    Devuelve False si no se ve qué campo ha sido: entonces el ``IntegrityError`` no es de este caso
    y quien llama debe volver a lanzarlo.
    """
    data = form.cleaned_data
    if User.objects.filter(username__iexact=data.get("username", "")).exists():
        form.add_error("username", SignUpForm.USERNAME_TAKEN)
    elif User.objects.filter(email__iexact=data.get("email", "")).exists():
        form.add_error("email", SignUpForm.EMAIL_TAKEN)
    else:
        return False
    return True


class InviteMemberForm(forms.Form):
    """El capitán invita por email: la cuenta la crea el propio jugador desde el enlace."""
    email = forms.EmailField(
        label=_("Email del jugador"),
        help_text=_("Le enviaremos un enlace para registrarse (o unirse con su cuenta) como miembro. Caduca en 24 horas."),
        widget=forms.EmailInput(attrs={"placeholder": _("nombre@correo.com"), "autocomplete": "off"}),
    )

    def __init__(self, *args, club=None, **kwargs):
        """``club``: club al que se invita (para comprobar si el email ya es miembro)."""
        self.club = club
        super().__init__(*args, **kwargs)

    def clean_email(self):
        """Normaliza el email y rechaza los de miembros del club o bloqueados."""
        email = self.cleaned_data["email"].strip().lower()
        if Membership.objects.filter(club=self.club, user__email__iexact=email).exists():
            raise forms.ValidationError(gettext("Ese email ya pertenece a un miembro del club."))
        if is_blocked(email):
            raise forms.ValidationError(gettext("No se puede invitar a este email."))
        # Un espacio por competición: quien ya tiene equipo en esta competición no podría aceptar.
        competition = self.club.rules if self.club is not None else None
        if competition is not None:
            for user in User.objects.filter(email__iexact=email):
                if club_of(user, competition.code) is not None:
                    raise forms.ValidationError(
                        gettext("Ese email ya tiene un equipo en %(competition)s y solo se puede tener uno por competición.")
                        % {"competition": competition.name})
        return email


class EmailChangeForm(forms.Form):
    """
    Cambio del email de la propia cuenta desde «Mi perfil». Pide la contraseña actual:
    con el email se entra en Zyra (y con Google, que entra en la cuenta de ese email).
    """
    email = forms.EmailField(
        label=_("Email nuevo"), max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "class": "form-control"}),
    )
    current_password = forms.CharField(
        label=_("Contraseña actual"), strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "class": "form-control"}),
    )

    def __init__(self, *args, user=None, **kwargs):
        """``user``: cuenta cuyo email se cambia."""
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_email(self):
        """Normaliza el email y rechaza el actual, los de otras cuentas y los bloqueados."""
        email = self.cleaned_data["email"].strip().lower()
        if email == (self.user.email or "").lower():
            raise forms.ValidationError(gettext("Ese ya es tu email."))
        if User.objects.filter(email__iexact=email).exclude(pk=self.user.pk).exists():
            raise forms.ValidationError(gettext("Ese email ya lo usa otra cuenta."))
        if is_blocked(email):
            raise forms.ValidationError(gettext("Este email no puede usarse en Zyra."))
        return email

    def clean_current_password(self):
        """Comprueba que la contraseña actual es la de la cuenta."""
        password = self.cleaned_data["current_password"]
        if not self.user.check_password(password):
            raise forms.ValidationError(gettext("La contraseña no es correcta."))
        return password


class PasswordRulesMixin:
    """
    Formularios de allauth para elegir contraseña nueva: etiquetas de Zyra y la misma
    lista de requisitos que el registro, marcada mientras se escribe.
    """
    def __init__(self, *args, **kwargs):
        """Traduce las etiquetas, quita los placeholders en inglés y añade la lista de requisitos."""
        super().__init__(*args, **kwargs)
        if "oldpassword" in self.fields:
            self.fields["oldpassword"].label = _("Contraseña actual")
            self.fields["oldpassword"].help_text = ""
            self.fields["oldpassword"].widget.attrs.pop("placeholder", None)
        password1, password2 = self.fields["password1"], self.fields["password2"]
        password1.label = _("Contraseña nueva")
        password1.help_text = password_rules(self.user)
        password1.widget.attrs["data-password-rules"] = "password-rules"
        password1.widget.attrs.pop("placeholder", None)
        password2.label = _("Repite la contraseña nueva")
        password2.help_text = ""
        password2.widget.attrs.pop("placeholder", None)


# Límites de «¿Has olvidado tu contraseña?» por hora: solicitudes por IP y por dirección de email.
RESET_IP_LIMIT, RESET_EMAIL_LIMIT, RESET_WINDOW = 5, 3, 60 * 60


class ZyraResetPasswordForm(ResetPasswordForm):
    """
    «¿Has olvidado tu contraseña?» con freno de envíos contra el spam y el acoso por correo.

    Pasado el límite (por IP o por dirección) no se envía nada, pero la respuesta es la misma
    pantalla de confirmación: así el freno no revela si la cuenta existe.
    """

    def clean_email(self):
        """
        Solo recibe el enlace el email principal de la cuenta (``User.email``): un email
        secundario o sin verificar que figure en allauth no sirve para recuperar la contraseña.
        """
        email = super().clean_email()
        typed = email.strip().lower()
        self.users = [u for u in self.users if (u.email or "").strip().lower() == typed]
        return email

    def save(self, request, **kwargs):
        """Envía el correo salvo que la IP o la dirección hayan superado su límite en la última hora."""
        email = self.cleaned_data["email"]
        if settings.RATE_LIMITS_ENABLED:
            by_ip = ratelimit.too_many(request, "password-reset", RESET_IP_LIMIT, RESET_WINDOW)
            by_email = ratelimit.add_hit(f"rl:password-reset-email:{email.strip().lower()}", RESET_WINDOW) > RESET_EMAIL_LIMIT
            if by_ip or by_email:
                return email
        return super().save(request, **kwargs)


class ZyraResetPasswordKeyForm(PasswordRulesMixin, ResetPasswordKeyForm):
    """Contraseña nueva desde el enlace del correo de «¿Has olvidado tu contraseña?»."""


class ZyraChangePasswordForm(PasswordRulesMixin, ChangePasswordForm):
    """Cambio de contraseña con la sesión iniciada (pide la actual)."""


class ZyraSetPasswordForm(PasswordRulesMixin, SetPasswordForm):
    """Primera contraseña de una cuenta creada con Google."""
