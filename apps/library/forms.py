from django import forms

from .models import Book, LibrarySettings


class BookForm(forms.ModelForm):
    copies = forms.IntegerField(
        min_value=0, max_value=50, initial=1, required=False,
        help_text="How many physical copies to add now (0 to 50).",
    )

    class Meta:
        model = Book
        fields = ["title", "author", "isbn", "category", "publisher"]

    def __init__(self, *args, with_copies=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not with_copies:
            del self.fields["copies"]

    def clean_title(self):
        return self.cleaned_data["title"].strip()

    def clean_copies(self):
        value = self.cleaned_data.get("copies")
        return 1 if value is None else value


class SettingsForm(forms.ModelForm):
    class Meta:
        model = LibrarySettings
        fields = ["student_loan_days", "staff_loan_days", "student_max_books",
                  "staff_max_books", "max_renewals", "fine_per_day"]